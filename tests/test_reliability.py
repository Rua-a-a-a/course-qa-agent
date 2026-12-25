"""Offline security/reliability checks. No actual API key or external calls."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app.api.dependencies import get_current_user
from app.api.main import create_app
from app.llm import LLMClient, LLMConfig, LLMError, load_config
from scripts.evaluation.evaluate_agent import evaluate_case
from scripts.chat import _safe_error_message

SECRET = "fake-private-test-value-123"


class ApiSafetyTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.app = create_app(evaluation_root=Path(self.root.name) / "runs")
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def test_invalid_login_does_not_echo_password(self):
        response = self.client.post("/api/auth/login", json={"username": "", "password": SECRET * 15})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn(SECRET, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        for error in response.json()["detail"]:
            self.assertEqual(set(error), {"loc", "type", "msg"})

    def test_malformed_json_does_not_echo_payload(self):
        response = self.client.post("/api/auth/login", content='{"password":"' + SECRET,
                                    headers={"Content-Type": "application/json"})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn(SECRET, response.text)

    def test_unexpected_handler_error_is_sanitized(self):
        with patch("app.api.routers.auth.get_user_by_username", side_effect=RuntimeError(SECRET)):
            with self.assertLogs("app.api.safe_errors", level="ERROR") as logs:
                response = self.client.post("/api/auth/login", json={"username": "student01", "password": "test-password"})
        self.assertEqual(response.status_code, 500)
        self.assertNotIn(SECRET, response.text + str(logs.output))
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_agent_and_trace_failure_leave_readable_error_and_unlock(self):
        self.app.dependency_overrides[get_current_user] = lambda: {"id": 123, "role": "student"}
        with patch("app.api.routers.sessions.session_belongs_to_user", return_value=True), \
             patch("app.api.routers.sessions.get_react_agent", side_effect=ValueError(SECRET)), \
             patch("app.api.routers.sessions.save_error_trace", side_effect=OSError(SECRET)) as trace:
            for _ in range(2):
                out = self.client.post("/api/sessions/test-session/messages", json={"question": "测试问题"})
                self.assertEqual(out.status_code, 502, out.text)
                self.assertNotIn(SECRET, out.text)
            self.assertEqual(trace.call_count, 2)
        self.assertFalse(self.app.state.model_operation_lock.locked())

    def test_openapi_and_admin_access(self):
        schema = self.client.get("/openapi.json")
        self.assertEqual(schema.status_code, 200)
        self.assertIn("/api/admin/evaluations", schema.json()["paths"])
        self.assertIn("/api/sessions/{session_id}/messages", schema.json()["paths"])
        self.assertIn("securitySchemes", schema.json()["components"])
        self.assertEqual(self.client.get("/api/admin/evaluations").status_code, 401)
        self.app.dependency_overrides[get_current_user] = lambda: {"id": 123, "role": "student"}
        self.assertEqual(self.client.get("/api/admin/evaluations").status_code, 403)


class LLMSafetyTests(unittest.TestCase):
    def test_environment_precedence_and_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text("DEEPSEEK_API_KEY=old\nLLM_TIMEOUT_SECONDS=60\n", encoding="utf-8")
            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": SECRET, "LLM_TIMEOUT_SECONDS": "90"}, clear=True):
                config = load_config(path)
                self.assertEqual(config.api_key, SECRET)
                self.assertEqual(config.timeout_seconds, 90)
                self.assertNotIn(SECRET, repr(config))
            for bad in ("0", "301", "nan", "inf", "invalid"):
                with patch.dict(os.environ, {"LLM_TIMEOUT_SECONDS": bad}, clear=True):
                    with self.assertRaises(LLMError):
                        load_config(path)

    def test_sdk_timeout_and_retry_cap(self):
        constructor = Mock()
        with patch.dict("sys.modules", {"openai": SimpleNamespace(OpenAI=constructor)}):
            client = LLMClient(LLMConfig(api_key=SECRET, timeout_seconds=90))
        constructor.assert_called_once()
        kwargs = constructor.call_args.kwargs
        self.assertEqual(kwargs["timeout"], 90)
        self.assertEqual(kwargs["max_retries"], 1)
        self.assertEqual(kwargs["base_url"], "https://api.deepseek.com")
        self.assertIs(client._client, constructor.return_value)

    def test_timeout_and_malformed_response_do_not_leak(self):
        sdk = Mock()
        client = LLMClient(LLMConfig(api_key=SECRET), client=sdk)
        create = sdk.chat.completions.create
        messages = [{"role": "user", "content": "测试"}]
        for error in (TimeoutError(SECRET), RuntimeError(SECRET)):
            create.side_effect = error
            with self.assertRaises(LLMError) as cm:
                client.complete(messages)
            self.assertNotIn(SECRET, str(cm.exception))
            if isinstance(error, TimeoutError):
                self.assertIn("超时", str(cm.exception))
        create.side_effect = None
        create.return_value = SimpleNamespace(choices=[SimpleNamespace(finish_reason=SECRET)])
        with self.assertRaises(LLMError) as cm:
            client.complete(messages)
        self.assertNotIn(SECRET, str(cm.exception))
        create.return_value = SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop")])
        with self.assertRaises(LLMError):
            client.complete(messages)

    def test_cli_error_does_not_echo_unknown_exception(self):
        for error in (ValueError(SECRET), RuntimeError(SECRET)):
            self.assertNotIn(SECRET, _safe_error_message(error))

    def test_evaluation_exception_is_sanitized(self):
        bad = Mock()
        bad.run.side_effect = RuntimeError(SECRET)
        case = {"case_id": "Q01", "original_question": "测试", "expected_tool": "教材检索",
                "evaluation_role": "retrieval", "expected_chapters": [1], "expected_printed_pages": [1]}
        row = evaluate_case(bad, case)
        self.assertEqual(row["status"], "execution_error")
        self.assertEqual(row["error_type"], "RuntimeError")
        self.assertNotIn(SECRET, json.dumps(row, ensure_ascii=False))
        self.assertTrue(row["error_message"])


if __name__ == "__main__":
    unittest.main()
