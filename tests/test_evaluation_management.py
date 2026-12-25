import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.dependencies import get_current_user
from app.api.evaluation_manager import EvaluationManager, EvaluationBusy, REPORT_FILES
from app.api.main import create_app


class FakeConversation:
    def __init__(self, gate=None):
        self.calls = []
        self.gate = gate

    def run(self, question, session_id=None):
        self.calls.append((question, session_id))
        if self.gate is not None:
            if not self.gate.wait(10):
                raise RuntimeError("test gate timeout")
        return SimpleNamespace(session_id=session_id, answer="模拟回答", status="answered",
            citation_status="verified", citations=[], tool_trace=[
                {"tool_name": "knowledge_base_search", "ok": True}],
            usage={"total_tokens": 12}, history_turns=1)


class EvaluationManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "runs"

    def test_permissions_validation_concurrency_and_downloads(self):
        gate = threading.Event()
        fake = FakeConversation(gate)
        app = create_app(evaluation_factory=lambda: fake, evaluation_root=self.root)
        manager = app.state.evaluation_manager
        self.addCleanup(manager.wait, 12)
        self.addCleanup(gate.set)
        with TestClient(app) as client:
            url = "/api/admin/evaluations"
            self.assertEqual(client.get(url).status_code, 401)
            app.dependency_overrides[get_current_user] = lambda: {"id": 2, "role": "student"}
            self.assertEqual(client.get(url).status_code, 403)
            self.assertEqual(client.post(url, json={"scope": "smoke", "confirm_api_cost": True}).status_code, 403)
            app.dependency_overrides[get_current_user] = lambda: {"id": 1, "role": "admin"}
            self.assertEqual(client.post(url, json={"scope": "smoke", "confirm_api_cost": False}).status_code, 422)
            self.assertEqual(client.post(url, json={"scope": "full", "confirm_api_cost": "true"}).status_code, 422)
            self.assertEqual(client.post(url, json={"scope": "arbitrary", "confirm_api_cost": True}).status_code, 422)
            self.assertFalse(self.root.exists())
            response = client.post(url, json={"scope": "smoke", "confirm_api_cost": True})
            self.assertEqual(response.status_code, 202, response.text)
            run_id = response.json()["id"]
            self.assertEqual(client.get(url).json()["active"], run_id)
            self.assertEqual(client.post(url, json={"scope": "smoke", "confirm_api_cost": True}).status_code, 409)
            self.assertEqual(client.get(f"{url}/{run_id}/reports/csv").status_code, 404)
            app.dependency_overrides[get_current_user] = lambda: {"id": 2, "role": "student"}
            self.assertEqual(client.post("/api/sessions/1/messages", json={"content": "测试"}).status_code, 409)
            self.assertEqual(client.get(f"{url}/{run_id}").status_code, 403)
            app.dependency_overrides[get_current_user] = lambda: {"id": 1, "role": "admin"}
            gate.set()
            manager.wait(12)
            result = client.get(f"{url}/{run_id}").json()
            self.assertEqual(result["status"], "completed", result)
            self.assertEqual(result["progress"], 1)
            self.assertEqual(result["rows"][0]["case_id"], "Q01")
            self.assertEqual(result["summary"]["total_cases"], 1)
            for kind, filename in REPORT_FILES.items():
                report = client.get(f"{url}/{run_id}/reports/{kind}")
                self.assertEqual(report.status_code, 200)
                self.assertIn(filename, report.headers["content-disposition"])
            self.assertEqual(client.get(f"{url}/{run_id}/reports/dataset").status_code, 404)
            self.assertEqual(client.get(f"{url}/invalid").status_code, 404)
            self.assertEqual(client.get(url).json()["active"], None)
            self.assertEqual(len(fake.calls), 1)

    def test_full_frozen_cases_and_persisted_history(self):
        fake = FakeConversation()
        manager = EvaluationManager(root=self.root, conversation_factory=lambda: fake)
        run = manager.start(scope="full", created_by=1)
        manager.wait(10)
        reopened = EvaluationManager(root=self.root)
        result = reopened.detail(run["id"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["progress"], 20)
        self.assertEqual([row["case_id"] for row in result["rows"]], [f"Q{i:02}" for i in range(1,21)])
        self.assertEqual(fake.calls[9][1], fake.calls[15][1])
        self.assertEqual(fake.calls[12][1], fake.calls[16][1])
        self.assertTrue(result["summary"]["manual_review_required"])
        self.assertEqual(reopened.list()["total"], 1)

    def test_invalid_dataset_and_shared_lock(self):
        bad = Path(self.temp.name) / "bad.jsonl"
        bad.write_text("tampered", encoding="utf-8")
        lock = threading.Lock()
        manager = EvaluationManager(root=self.root, dataset=bad, operation_lock=lock)
        with self.assertRaises(ValueError):
            manager.start(scope="smoke", created_by=1)
        self.assertFalse(lock.locked())
        lock.acquire()
        try:
            with self.assertRaises(EvaluationBusy):
                manager.start(scope="smoke", created_by=1)
        finally:
            lock.release()
        self.assertFalse(self.root.exists())

    def test_interrupted_run_retains_completed_rows(self):
        run_id = "a" * 32
        folder = self.root / run_id
        folder.mkdir(parents=True)
        (folder / "run.json").write_text(json.dumps({"id": run_id, "status": "running", "scope": "full", "total": 20}), encoding="utf-8")
        (folder / "agent_evaluation_progress.jsonl").write_bytes(b'{"case_id":"Q01"}\n{"unfinished":')
        manager = EvaluationManager(root=self.root)
        result = manager.detail(run_id)
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(result["progress"], 1)
        self.assertEqual(result["reports"], [])

    def test_error_redaction(self):
        class Broken:
            def run(self, *args, **kwargs):
                raise RuntimeError("sensitive-test-value")
        manager = EvaluationManager(root=self.root, conversation_factory=Broken)
        run = manager.start(scope="smoke", created_by=1)
        manager.wait(10)
        detail = manager.detail(run["id"])
        self.assertEqual(detail["status"], "completed")
        self.assertEqual(detail["summary"]["execution_error_cases"], 1)
        self.assertNotIn("sensitive-test-value", json.dumps(detail))
        self.assertNotIn("sensitive-test-value", manager.report(run["id"], "jsonl").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
