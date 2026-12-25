import csv
import io
import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.dependencies import require_admin
from app.api.repositories import get_trace
from app.api import quality_repository as repo

router = APIRouter(prefix="/admin/quality", tags=["admin quality"])
Category = Literal["retrieval","factual","citation","tool","incomplete","execution","other"]
Verdict = Literal["pending","pass","partial","fail"]
Status = Literal["open","resolved"]


def _eval(request, run_id):
    try:
        detail = request.app.state.evaluation_manager.detail(run_id)
    except KeyError:
        raise HTTPException(404, "评测不存在。") from None
    if detail["status"] == "running":
        raise HTTPException(409, "评测尚未结束。")
    return detail


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            raise HTTPException(503, "请先执行 python -m scripts.database.migrate_quality") from None
        raise


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid",str_strip_whitespace=True)
    verdict: Verdict
    category: Category | None = None
    notes: str = Field(default="",max_length=4000)

    @model_validator(mode="after")
    def require_reason(self):
        if self.verdict in ("partial","fail") and (not self.category or not self.notes):
            raise ValueError("部分通过或不通过必须选择错误类别并填写原因")
        if self.verdict in ("pending","pass"):
            self.category = None
        return self


class TraceCase(BaseModel):
    model_config = ConfigDict(extra="forbid",str_strip_whitespace=True)
    category: Category
    reason: str = Field(min_length=1,max_length=4000)


class CaseUpdate(TraceCase):
    status: Status
    resolution_note: str = Field(default="",max_length=4000)

    @model_validator(mode="after")
    def require_resolution(self):
        if self.status == "resolved" and not self.resolution_note:
            raise ValueError("已处理需填写处理说明")
        if self.status == "open":
            self.resolution_note = ""
        return self


@router.get("/reviews/{run_id}")
def get_reviews(run_id:str,request:Request,_admin=Depends(require_admin)):
    _eval(request,run_id)
    return _call(repo.reviews,run_id)


@router.put("/reviews/{run_id}/{case_id}")
def put_review(run_id:str,case_id:str,payload:Review,request:Request,admin=Depends(require_admin)):
    detail = _eval(request,run_id)
    row = next((r for r in detail["rows"] if r["case_id"] == case_id),None)
    if not row:
        raise HTTPException(404,"评测题目不存在。")
    return _call(repo.save_review,run_id,row,payload.verdict,payload.category,payload.notes,admin["id"])


@router.post("/traces/{trace_id}/bad-case")
def trace_case(trace_id:str,payload:TraceCase,admin=Depends(require_admin)):
    trace = get_trace(trace_id)
    if not trace:
        raise HTTPException(404,"Trace 不存在。")
    return _call(repo.archive_trace,trace,payload.category,payload.reason,admin["id"])


@router.get("/bad-cases")
def cases(status:Status | None=None,category:Category | None=None,
          source_type:Literal["evaluation","trace"] | None=None,
          limit:int=Query(50,ge=1,le=100),offset:int=Query(0,ge=0,le=100000),
          _admin=Depends(require_admin)):
    return _call(repo.list_cases,status,category,source_type,limit,offset)


def _cell(value):
    if value is None:
        return ""
    value = str(value)
    # Spreadsheet formula injection prevention for answers, questions, and notes.
    if value.lstrip().startswith(("=","+","-","@")) or value.startswith(("\t","\r","\n")):
        return "'" + value
    return value


def _csv(name, fields, rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(fields)
    for row in rows:
        writer.writerow([_cell(row.get(f)) for f in fields])
    return Response(content=stream.getvalue().encode("utf-8-sig"),media_type="text/csv",
        headers={"Content-Disposition":f'attachment; filename="{name}"',"Cache-Control":"private, no-store"})


@router.get("/bad-cases/export")
def export_cases(status:Status | None=None,category:Category | None=None,
                 source_type:Literal["evaluation","trace"] | None=None,_admin=Depends(require_admin)):
    rows = _call(repo.export_rows,status,category,source_type)
    return _csv("bad_cases.csv",["id","source_type","run_id","case_id","trace_id","question","answer",
                "citations_json","category","reason","status","resolution_note","created_by","updated_by",
                "created_at","updated_at"],rows)


@router.get("/reviews/{run_id}/export")
def export_reviews(run_id:str,request:Request,_admin=Depends(require_admin)):
    detail=_eval(request,run_id)
    records=_call(repo.reviews,run_id)
    reviews=records["reviews"]
    rows=[]
    for row in detail["rows"]:
        case_id=row["case_id"]
        review=reviews.get(case_id,{})
        rows.append({**row,"verdict":review.get("verdict","pending"),"category":review.get("category"),
                     "notes":review.get("notes"),"reviewed_by":review.get("reviewed_by"),
                     "updated_at":review.get("updated_at"),"bad_case_id":records["bad_cases"].get(case_id,{}).get("id")})
    return _csv("admin_manual_reviews.csv",["case_id","question","answer","verdict","category","notes",
                "reviewed_by","updated_at","bad_case_id"],rows)


@router.get("/bad-cases/{case_id}")
def case_detail(case_id:int,_admin=Depends(require_admin)):
    row=_call(repo.get_case,case_id)
    if not row:
        raise HTTPException(404,"案例不存在。")
    return row


@router.patch("/bad-cases/{case_id}")
def patch_case(case_id:int,payload:CaseUpdate,admin=Depends(require_admin)):
    row=_call(repo.update_case,case_id,payload.category,payload.reason,payload.status,
              payload.resolution_note,admin["id"])
    if not row:
        raise HTTPException(404,"案例不存在。")
    return row
