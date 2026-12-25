"""Create a local student or admin account without placing passwords in shell history."""
from __future__ import annotations

import argparse
import getpass
import re
import sys

from app.api.repositories import create_user
from app.api.security import hash_password


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="创建课程知识库问答 Agent 用户")
    parser.add_argument("--username", required=True, help="登录用户名，3—32位字母、数字、点、下划线或短横线")
    parser.add_argument("--role", required=True, choices=("student", "admin"), help="用户角色")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", args.username):
        print("用户名格式无效：仅允许字母、数字、点、下划线、短横线，长度3—32。", file=sys.stderr)
        return 2
    password = getpass.getpass("设置密码（8—128位）：")
    confirm = getpass.getpass("再次输入密码：")
    if password != confirm:
        print("两次密码不一致。", file=sys.stderr)
        return 2
    try:
        password_hash = hash_password(password)
        user_id = create_user(args.username, password_hash, args.role)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:
        if "UNIQUE constraint failed" in str(exc):
            print("该用户名已经存在。", file=sys.stderr)
            return 2
        raise
    print(f"用户创建成功：id={user_id}, username={args.username}, role={args.role}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
