from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.dependencies import require_admin
from app.api.repositories import get_trace, list_traces
from app.api.schemas import TraceSummary

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/traces", response_model=list[TraceSummary], summary="管理员查看问答 Trace 列表")
def traces(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
    _admin: dict = Depends(require_admin),
):
    return list_traces(limit, offset)


@router.get("/traces/{trace_id}", summary="管理员查看 Trace 详情")
def trace_detail(trace_id: str, _admin: dict = Depends(require_admin)):
    item = get_trace(trace_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Trace 不存在。")
    return item
