from __future__ import annotations

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.database import connect_db
from app.api.security import decode_access_token
from app.api.accounts import ensure_account_schema

_bearer = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="请先登录。", headers={"WWW-Authenticate": "Bearer"})
    payload = decode_access_token(credentials.credentials)
    if not payload:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录凭证无效或已过期。", headers={"WWW-Authenticate": "Bearer"})
    conn = connect_db()
    try:
        ensure_account_schema(conn)
        row = conn.execute(
            "SELECT id, username, role, created_at, is_active, token_version FROM users WHERE id = ?",
            (payload["sub"],),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户不存在或已被删除。", headers={"WWW-Authenticate": "Bearer"})
    version = payload.get("ver", 0)  # Previously issued tokens start at revision zero.
    if not row["is_active"] or type(version) is not int or version != row["token_version"]:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="账号已禁用或登录凭证已失效。", headers={"WWW-Authenticate": "Bearer"})
    return {key: row[key] for key in ("id", "username", "role", "created_at")}


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="当前账号没有管理员权限。")
    return user


def require_student(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "student":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="当前账号没有学生端访问权限。")
    return user
