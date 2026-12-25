"""Local, single-server evaluation jobs; reuse the frozen evaluator's case logic."""
from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from scripts.evaluation import evaluate_agent as evaluator

BASELINE_SHA256 = "327fe29ff0d98445a23e5e5776eb1a7c3d18cb7082f147c11c7a387a279d2663"
RESULT_ROOT = evaluator.ROOT / "evaluation" / "results" / "admin_runs"
REPORT_FILES = {
    "jsonl": "agent_evaluation_results.jsonl",
    "csv": "agent_evaluation_results.csv",
    "summary": "agent_evaluation_summary.json",
    "review": "agent_manual_review.csv",
    "markdown": "agent_evaluation_summary.md",
}
_ID = re.compile(r"[0-9a-f]{32}")


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class EvaluationBusy(Exception):
    pass


class EvaluationManager:
    def __init__(self, *, root=RESULT_ROOT, dataset=evaluator.DEFAULT_DATASET,
                 operation_lock=None, conversation_factory=None):
        self.root = Path(root).resolve()
        self.dataset = Path(dataset)
        self.operation_lock = operation_lock or threading.Lock()
        self.conversation_factory = conversation_factory
        self._lock = threading.RLock()
        self._active = None
        self._thread = None

    def _folder(self, run_id):
        if not isinstance(run_id, str) or not _ID.fullmatch(run_id):
            raise KeyError(run_id)
        folder = self.root / run_id
        if folder.resolve().parent != self.root or not folder.is_dir():
            raise KeyError(run_id)
        return folder

    @staticmethod
    def _write(folder, status):
        target = folder / "run.json"
        temp = folder / "run.json.tmp"
        temp.write_text(json.dumps(status, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        temp.replace(target)

    @staticmethod
    def _read_rows(folder):
        path = folder / "agent_evaluation_progress.jsonl"
        if not path.is_file():
            return []
        # A polling reader may see an unfinished last line. Only completed lines count.
        return [json.loads(line) for line in path.read_bytes().splitlines(keepends=True)
                if line.endswith(b"\n") and line.strip()]

    def start(self, *, scope, created_by, regression=None):
        if scope not in ("smoke", "full", "regression", "regression_test"):
            raise ValueError("无效评测范围。")
        with self._lock:
            if self._active or not self.operation_lock.acquire(blocking=False):
                raise EvaluationBusy("当前有评测、问答或知识库操作正在运行，请稍后再试。")
            run_id = None
            try:
                if scope in ("smoke", "full"):
                    raw = self.dataset.read_bytes()
                    if hashlib.sha256(raw).hexdigest() != BASELINE_SHA256:
                        raise ValueError("冻结评测集指纹不匹配，已停止。")
                else:
                    if not regression or regression["source_status"] != "resolved":
                        raise ValueError("回归样本不存在或来源案例尚未处理。")
                    required_type = "test" if scope == "regression_test" else "real"
                    if regression["sample_type"] != required_type:
                        raise ValueError("评测范围与样本类型不匹配。")
                    case = dict(regression["case"])
                    case["sample_type"] = required_type
                    case["sample_updated_at"] = regression["updated_at"]
                    raw = (json.dumps(case, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
                run_id = uuid4().hex
                folder = self.root / run_id
                folder.mkdir(parents=True, exist_ok=False)
                snapshot = folder / "dataset.jsonl"
                snapshot.write_bytes(raw)
                if scope in ("smoke","full"):
                    cases, sha = evaluator.load_cases(snapshot)
                    if scope == "smoke":
                        cases = cases[:1]
                else:
                    cases, sha = [case], hashlib.sha256(raw).hexdigest()
                status = {"id": run_id, "scope": scope, "status": "running",
                          "total": len(cases), "created_by": created_by,
                          "dataset_sha256": sha, "created_at": utc_now(),
                          "finished_at": None, "error": None}
                if regression and scope.startswith("regression"):
                    status["bad_case_id"] = regression["bad_case_id"]
                self._write(folder, status)
                self._active = run_id
                self._thread = threading.Thread(target=self._run,
                    args=(folder, status, cases, sha), daemon=True, name="admin-evaluation")
                self._thread.start()
                return {**status, "progress": 0}
            except Exception:
                self._active = None
                self.operation_lock.release()
                if run_id is not None and (self.root / run_id / "run.json").is_file():
                    status.update(status="failed", finished_at=utc_now(), error="无法启动评测。")
                    self._write(self.root / run_id, status)
                raise

    def _run(self, folder, status, cases, sha):
        conversation = None
        rows = []
        try:
            if self.conversation_factory is None:
                from app.agent.conversation import ConversationAgent
                factory = ConversationAgent
            else:
                factory = self.conversation_factory
            conversation = factory()
            model = evaluator._model_name(conversation)
            with (folder / "agent_evaluation_progress.jsonl").open("w", encoding="utf-8", newline="\n") as f:
                for case in cases:
                    row = evaluator.evaluate_case(conversation, case)
                    if row.get("error_message"):
                        # Existing evaluator records exception messages; do not expose them via web reports.
                        row["error_message"] = "本题执行异常，请检查本地服务配置。"
                    if status["scope"].startswith("regression"):
                        row["source_bad_case_id"] = case["source_bad_case_id"]
                        row["sample_type"] = case["sample_type"]
                        row["citation_expectation"] = case["citation_expectation"]
                        row["expected_citation_candidate_pass"] = (
                            row.get("citation_status") == "verified" if case["citation_expectation"] == "required"
                            else not row.get("citations") and not row.get("error_type")
                        )
                    rows.append(row)
                    f.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
                    f.flush()
            summary = evaluator.build_summary(rows, sha, model)
            if status["scope"].startswith("regression"):
                textbook = [r for r in rows if r["citation_expectation"] == "required"]
                verified = sum(r.get("citation_status") == "verified" for r in textbook)
                checked = [r for r in textbook if r["citation_scope"].get("scope_check_applicable")]
                matched = sum(r["citation_scope"].get("metadata_scope_match") is True for r in checked)
                summary.update(dataset="bad_case_regression_test" if status["scope"] == "regression_test" else "bad_case_regression",
                    textbook_cases=len(textbook), citation_verified_count=verified,
                    citation_verified_rate=verified/len(textbook) if textbook else None,
                    citation_metadata_scope_checked_cases=len(checked),
                    citation_metadata_scope_match_count=matched,
                    citation_metadata_scope_match_rate=matched/len(checked) if checked else None,
                    source_bad_case_id=status["bad_case_id"],
                    expected_citation_candidate_pass=rows[0]["expected_citation_candidate_pass"])
            evaluator.write_outputs(rows, summary, folder)
            if status["scope"].startswith("regression"):
                report=folder/REPORT_FILES["markdown"]
                lines=report.read_text(encoding="utf-8").splitlines()
                lines=[line for line in lines if not line.startswith(("- Q16 ","- Q17 ","- Q20 "))]
                lines.insert(2, "- 回归来源：BC" + str(status["bad_case_id"]) + ("（功能验收测试，不计入正式回归）" if status["scope"] == "regression_test" else "（正式回归）"))
                lines.insert(3, "- 预期引用状态预检查：" + str(summary["expected_citation_candidate_pass"]))
                report.write_text("\n".join(lines)+"\n",encoding="utf-8",newline="\n")
            status = {**status, "status": "completed", "finished_at": utc_now()}
        except Exception:
            status = {**status, "status": "failed", "finished_at": utc_now(),
                      "error": "评测未完成，请检查本地模型、知识库和API配置。已保留完成的题目。"}
        finally:
            try:
                if conversation is not None:
                    close = getattr(conversation, "close", None)
                    if callable(close):
                        close()
            except Exception:
                pass
            with self._lock:
                try:
                    self._write(folder, status)
                finally:
                    self._active = None
                    self.operation_lock.release()

    def detail(self, run_id, *, include_rows=True):
        with self._lock:
            folder = self._folder(run_id)
            status = json.loads((folder / "run.json").read_text(encoding="utf-8"))
            if status["status"] == "running" and self._active != run_id:
                # A reload or process shutdown cannot resume an in-flight model call.
                status.update(status="interrupted", finished_at=utc_now(),
                              error="服务已重启或任务中断；已保留完成的题目。")
                self._write(folder, status)
            rows = self._read_rows(folder)
            result = {**status, "progress": len(rows), "summary": None, "reports": []}
            if status["status"] == "completed":
                result["summary"] = json.loads((folder / REPORT_FILES["summary"]).read_text(encoding="utf-8"))
                result["reports"] = [key for key, name in REPORT_FILES.items()
                                     if (folder / name).is_file()]
            if include_rows:
                result["rows"] = rows
            return result

    def list(self, limit=50, offset=0):
        with self._lock:
            folders = [] if not self.root.is_dir() else sorted(
                (p for p in self.root.iterdir() if _ID.fullmatch(p.name) and p.is_dir()
                 and (p / "run.json").is_file()),
                key=lambda p: (p / "run.json").stat().st_mtime, reverse=True)
            records = [self.detail(p.name, include_rows=False) for p in folders[offset:offset+limit]]
            return {"items": records, "total": len(folders), "active": self._active}

    def report(self, run_id, kind):
        if kind not in REPORT_FILES:
            raise KeyError(kind)
        with self._lock:
            detail = self.detail(run_id, include_rows=False)
            folder = self._folder(run_id)
            path = folder / REPORT_FILES[kind]
            if detail["status"] != "completed" or path.resolve().parent != folder.resolve() or not path.is_file():
                raise KeyError(kind)
            return path

    def wait(self, timeout=None):
        """Used by tests / graceful server shutdown, never by the start endpoint."""
        if self._thread:
            self._thread.join(timeout)
