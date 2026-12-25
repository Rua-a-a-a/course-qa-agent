"""Strict public account input/output models, never expose password hashes."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.api.schemas import UserPublic


class NewStudent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)

    @field_validator("username", mode="before")
    @classmethod
    def clean_username(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("username")
    @classmethod
    def validate_username(cls, value):
        if not value[0].isalnum() or not all(c.isalnum() or c in "_.-" for c in value):
            raise ValueError("用户名只能包含字母、数字、汉字、下划线、点及连字符，并以字母或数字开头。")
        return value

    @model_validator(mode="after")
    def match(self):
        if self.password != self.confirm_password:
            raise ValueError("两次密码不一致。")
        if not self.password.strip():
            raise ValueError("密码不能全为空白。")
        return self


class PasswordReset(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)

    @model_validator(mode="after")
    def match(self):
        if self.password != self.confirm_password or not self.password.strip():
            raise ValueError("密码无效或两次输入不一致。")
        return self


class AccountStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_active: bool = Field(strict=True)


class AccountPublic(UserPublic):
    is_active: bool


class AccountList(BaseModel):
    total: int
    items: list[AccountPublic]
