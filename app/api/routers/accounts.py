from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from app.api.dependencies import require_admin
from app.api.account_schemas import NewStudent, PasswordReset, AccountStatus, AccountPublic, AccountList
from app.api import accounts

router = APIRouter(prefix="/admin/users", tags=["admin accounts"], dependencies=[Depends(require_admin)])


@router.get("", response_model=AccountList, summary="管理员查询账号")
def list_users(q: str = Query("", max_length=64), role: Literal["student","admin"] | None = None,
               is_active: bool | None = None, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return accounts.list_accounts(q.strip(), role, is_active, limit, offset)


@router.post("", response_model=AccountPublic, status_code=201, summary="管理员创建学生账号")
def create(payload: NewStudent):
    try:
        return accounts.create_student(payload.username, payload.password)
    except ValueError as exc:
        raise HTTPException(409, "用户名已存在。") from exc


def _update(user_id, **kwargs):
    try:
        return accounts.update_student(user_id, **kwargs)
    except LookupError as exc:
        raise HTTPException(404, "账号不存在。") from exc
    except PermissionError as exc:
        raise HTTPException(403, "管理员账号受保护。") from exc


@router.patch("/{user_id}/status", response_model=AccountPublic, summary="启用或禁用学生账号")
def set_status(user_id: int, payload: AccountStatus):
    return _update(user_id, active=payload.is_active)


@router.put("/{user_id}/password", response_model=AccountPublic, summary="重置学生密码并撤销旧凭证")
def reset_password(user_id: int, payload: PasswordReset):
    return _update(user_id, password=payload.password)
