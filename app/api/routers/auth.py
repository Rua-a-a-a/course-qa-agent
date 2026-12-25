from fastapi import APIRouter, Depends, HTTPException, status

from app.api.dependencies import get_current_user
from app.api import accounts
from app.api.accounts import login_record as get_user_by_username
from app.api.account_schemas import NewStudent, AccountPublic
from app.api.schemas import LoginRequest, LoginResponse, UserPublic
from app.api.security import create_access_token, verify_password

router = APIRouter(prefix="/auth", tags=["authentication"])


@router.post("/login", response_model=LoginResponse, summary="用户登录")
def login(payload: LoginRequest):
    user = get_user_by_username(payload.username.strip())
    if user is None or not user["is_active"] or not verify_password(payload.password, user["password_hash"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误。")
    token, expires_in = create_access_token(user["id"], user["token_version"])
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "user": {key: user[key] for key in ("id", "username", "role", "created_at")},
    }


@router.post("/register", response_model=AccountPublic, status_code=201, summary="注册学生账号")
def register(payload: NewStudent):
    try:
        return accounts.create_student(payload.username, payload.password)
    except ValueError as exc:
        raise HTTPException(409, "用户名已存在。") from exc


@router.get("/me", response_model=UserPublic, summary="获取当前登录用户")
def me(user: dict = Depends(get_current_user)):
    return user
