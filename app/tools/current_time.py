"""Local clock data; no model, internet, or textbook retrieval."""
from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .models import ToolArgs


# These zones currently use fixed offsets year-round. No Windows tzdata dependency.
Zone = Literal["Asia/Shanghai", "Asia/Tokyo", "UTC"]
OFFSETS = {"Asia/Shanghai":8,"Asia/Tokyo":9,"UTC":0}
WEEKDAYS = ("星期一","星期二","星期三","星期四","星期五","星期六","星期日")


class CurrentTimeArgs(ToolArgs):
    timezone: Zone = Field(default="Asia/Shanghai",description="时区：Asia/Shanghai（北京时间，默认）、Asia/Tokyo（日本时间）、UTC。")


class CurrentTimeResult(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    timezone: Zone
    datetime: str
    weekday: Literal["星期一","星期二","星期三","星期四","星期五","星期六","星期日"]

    @model_validator(mode="after")
    def validate_time(self):
        value=datetime.fromisoformat(self.datetime)
        if (value.utcoffset()!=timedelta(hours=OFFSETS[self.timezone])
                or value.isoformat(timespec="seconds")!=self.datetime
                or self.weekday!=WEEKDAYS[value.weekday()]):
            raise ValueError("时区、时间格式或星期不匹配")
        return self


def current_time(args: CurrentTimeArgs) -> dict:
    current=datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=OFFSETS[args.timezone])))
    return CurrentTimeResult(timezone=args.timezone,datetime=current.isoformat(timespec="seconds"),
                             weekday=WEEKDAYS[current.weekday()]).model_dump()


TIME_TOOL_PROMPT = """
当前时间查询补充规则：
- 用户明确询问现在的日期、星期或当前时间时，必须调用 current_time 获取本轮系统时间；不得按照模型记忆或上一轮时间推测。
- 没有指定时区时使用 Asia/Shanghai（北京时间）；支持 Asia/Tokyo（日本时间）和 UTC。其他时区不要猜测，说明当前工具支持的范围。
- 时间工具结果不是教材证据，不添加教材引用；向用户说明所返回时间的时区。若工具执行失败，不得编造时间。
- 教材中的时间概念、项目进度或开发周期问题，仍按原有教材检索规则处理。
"""
