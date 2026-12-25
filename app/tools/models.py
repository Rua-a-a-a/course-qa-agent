"""Validated tool arguments. No model or vector index is initialized here."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SearchArgs(ToolArgs):
    query: str = Field(min_length=1, max_length=1000, description="独立、明确的中文教材检索问题。追问须补全所指概念。")
    top_k: int = Field(default=5, ge=1, le=10, description="原始向量检索种子数量；扩展后的结果可能多于此值。一般保持默认5。")
    chapter_filter: int | None = Field(default=None, ge=1, description="可选正整数章节过滤，仅在已知章节时设置。")
    chunk_type: Literal["body_text", "visual_asset"] | None = Field(default=None, description="可选类型过滤：正文或视觉对象。一般不设置；查具体图表编号时保留默认或选择visual_asset。")

    @field_validator("query")
    @classmethod
    def clean_query(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("检索问题不能为空")
        return v.strip()

    @field_validator("chapter_filter", mode="before")
    @classmethod
    def strict_chapter(cls, v):
        if v is not None and type(v) is not int:
            raise ValueError("章节必须为正整数")
        return v


class CourseInfoArgs(ToolArgs):
    query_type: Literal["overview", "textbook", "coverage", "chapters"] = Field(default="overview", description="overview:全部课程信息；textbook:教材；coverage:计划及实际语料范围；chapters:当前有效章节目录。")


class CalculatorArgs(ToolArgs):
    expression: str = Field(min_length=1, max_length=128, description="单个算术表达式，例如3*6、(20+5)/2、2**3；支持×、÷，不支持变量或函数。")
