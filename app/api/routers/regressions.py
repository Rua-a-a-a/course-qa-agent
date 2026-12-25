from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from app.api.dependencies import require_admin
from app.api import regression_repository as repo
from app.api.quality_repository import get_case
import sqlite3


def _call(fn,*args):
    try:
        return fn(*args)
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            raise HTTPException(503,"请先执行 python -m scripts.database.migrate_regression") from None
        raise

from app.api.regression_repository import RegressionConflict

router=APIRouter(prefix="/admin/regressions",tags=["admin regressions"])


class Sample(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)
    sample_type: Literal["real","test"]
    question: str=Field(min_length=1,max_length=2000)
    expected_tool: Literal["教材检索","课程信息查询","计算器"]
    answer_points: list[str]=Field(min_length=1,max_length=30)
    expected_chapters: list[int]=Field(default_factory=list,max_length=30)
    expected_pages: list[int]=Field(default_factory=list,max_length=100)
    citation_expectation: Literal["required","none"]
    acceptance_criteria: str=Field(min_length=1,max_length=4000)
    confirm_standalone: StrictBool

    @model_validator(mode="after")
    def validate_sample(self):
        if not self.confirm_standalone:
            raise ValueError("必须确认问题无须依赖原会话历史")
        self.answer_points=[p.strip() for p in self.answer_points]
        if any(not p or len(p)>1000 for p in self.answer_points):
            raise ValueError("答案要点不能为空且单条不得超过1000字")
        for values in (self.expected_chapters,self.expected_pages):
            if any(value<1 or value>10000 for value in values):
                raise ValueError("章号、页码必须为有效正整数")
        if self.citation_expectation=="required":
            if self.expected_tool!="教材检索" or not self.expected_chapters or not self.expected_pages:
                raise ValueError("需要教材引用时必须填写预期章号和印刷页码")
        elif self.expected_chapters or self.expected_pages:
            raise ValueError("无需教材引用时不填写章号页码")
        return self


@router.get("")
def samples(_admin=Depends(require_admin)):
    return {"items":_call(repo.list_samples)}


@router.get("/{case_id}")
def sample(case_id:int,_admin=Depends(require_admin)):
    return _call(repo.get_sample,case_id)


@router.put("/{case_id}")
def save(case_id:int,payload:Sample,request:Request,admin=Depends(require_admin)):
    if payload.sample_type == "real":
        source = _call(get_case,case_id)
        if source and source["source_type"] == "evaluation":
            try:
                run = request.app.state.evaluation_manager.detail(source["run_id"],include_rows=False)
            except KeyError:
                raise HTTPException(409,"无法确认原评测来源；不可纳入正式回归。") from None
            if run["scope"] == "regression_test":
                raise HTTPException(409,"验收回归产生的案例不能纳入正式回归。")
    case={
        "case_id":f"BC{case_id}",
        "original_question":payload.question,
        "evaluation_role":"bad_case_regression",
        "question_type":"bad_case_regression",
        "expected_tool":payload.expected_tool,
        "verified_answer_points":payload.answer_points,
        "expected_chapters":sorted(set(payload.expected_chapters)),
        "expected_printed_pages":sorted(set(payload.expected_pages)),
        "citation_expectation":payload.citation_expectation,
        "acceptance_criteria":payload.acceptance_criteria,
        "source_bad_case_id":case_id,
    }
    try:
        return _call(repo.save_sample,case_id,payload.sample_type,case,admin["id"])
    except KeyError:
        raise HTTPException(404,"案例不存在。") from None
    except RegressionConflict as exc:
        raise HTTPException(409,str(exc)) from None
