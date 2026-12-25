from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, StrictBool, Field, model_validator
from app.api import regression_repository
from app.api.routers.regressions import _call as regression_call

from app.api.dependencies import require_admin
from app.api.evaluation_manager import EvaluationBusy

router = APIRouter(prefix="/admin/evaluations", tags=["admin evaluations"])


class StartEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Literal["smoke", "full", "regression", "regression_test"]
    bad_case_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_scope(self):
        if self.scope.startswith("regression") != (self.bad_case_id is not None):
            raise ValueError("回归评测必须指定案例编号；冻结评测不可指定案例编号")
        return self
    confirm_api_cost: StrictBool


@router.post("", status_code=202)
def start(payload: StartEvaluation, request: Request, admin=Depends(require_admin)):
    if not payload.confirm_api_cost:
        raise HTTPException(422, "必须确认本次评测将产生API调用费用。")
    sample = None
    if payload.bad_case_id is not None:
        sample = regression_call(regression_repository.get_sample, payload.bad_case_id)
        if sample is None:
            raise HTTPException(404,"回归样本不存在。")
        kind = "test" if payload.scope == "regression_test" else "real"
        if sample["source_status"] != "resolved" or sample["sample_type"] != kind:
            raise HTTPException(409,"样本类型不匹配或来源案例未处理。")
    try:
        return request.app.state.evaluation_manager.start(scope=payload.scope, created_by=admin["id"], regression=sample)
    except EvaluationBusy as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError:
        raise HTTPException(409, "评测集校验失败，请检查冻结评测文件。") from None
    except Exception:
        raise HTTPException(503, "评测启动失败，请检查本地服务配置。") from None


@router.get("")
def list_runs(request: Request, limit: int = Query(50, ge=1, le=100),
              offset: int = Query(0, ge=0, le=100000), _admin=Depends(require_admin)):
    return request.app.state.evaluation_manager.list(limit, offset)


@router.get("/{run_id}")
def detail(run_id: str, request: Request, _admin=Depends(require_admin)):
    try:
        return request.app.state.evaluation_manager.detail(run_id)
    except KeyError:
        raise HTTPException(404, "评测记录不存在。") from None


@router.get("/{run_id}/reports/{kind}")
def download(run_id: str, kind: str, request: Request, _admin=Depends(require_admin)):
    try:
        path = request.app.state.evaluation_manager.report(run_id, kind)
    except KeyError:
        raise HTTPException(404, "评测报告不存在或评测尚未完成。") from None
    return FileResponse(path, filename=path.name, headers={"Cache-Control": "private, no-store"})
