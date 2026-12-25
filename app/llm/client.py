from __future__ import annotations

import os
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]


class LLMError(RuntimeError):
    """A safe, user-facing configuration or request failure."""


@dataclass(frozen=True)
class LLMConfig:
    api_key: str = field(repr=False)
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"
    timeout_seconds: float = 60.0
    max_tokens: int = 2048

    def __post_init__(self):
        if not self.api_key.strip():
            raise LLMError("DEEPSEEK_API_KEY 为空，请在项目根目录的 .env 中填写。")
        # This course project uses only the official API, never a proxy.
        if self.base_url.rstrip("/") != "https://api.deepseek.com":
            raise LLMError("本项目仅允许 DeepSeek 官方 API 地址 https://api.deepseek.com。")
        if not self.model.strip() or not 0 < self.timeout_seconds <= 300:
            raise LLMError("模型名称或超时配置无效。")
        if not 1 <= self.max_tokens <= 8192:
            raise LLMError("LLM_MAX_TOKENS 必须为 1—8192。")


def load_config(env_path: Path | None = None) -> LLMConfig:
    values = dotenv_values(env_path or ROOT / ".env", interpolate=False)

    def get(name: str, default: str = "") -> str:
        value = os.environ.get(name, values.get(name))
        return default if value is None else str(value).strip()

    try:
        return LLMConfig(
            api_key=get("DEEPSEEK_API_KEY"),
            base_url=get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
            model=get("DEEPSEEK_MODEL", "deepseek-flash"),
            timeout_seconds=float(get("LLM_TIMEOUT_SECONDS", "60")),
            max_tokens=int(get("LLM_MAX_TOKENS", "2048")),
        )
    except (TypeError, ValueError):
        raise LLMError("LLM_TIMEOUT_SECONDS 或 LLM_MAX_TOKENS 配置格式错误。") from None


class LLMClient:
    """One reusable synchronous client. Agent orchestration is a separate layer."""

    def __init__(self, config: LLMConfig | None = None, *, client: Any = None):
        self.config = config or load_config()
        if client is None:
            try:
                from openai import OpenAI
            except ImportError:
                raise LLMError("请先安装 requirements.txt 中的依赖。") from None
            # Do not enable verbose SDK logging of request bodies/configuration.
            logging.getLogger("openai").setLevel(logging.WARNING)
            try:
                client = OpenAI(api_key=self.config.api_key,
                                base_url=self.config.base_url,
                                timeout=self.config.timeout_seconds, max_retries=1)
            except Exception:
                raise LLMError("DeepSeek 客户端初始化失败，请检查模型服务配置。") from None
        self._client = client

    def complete(self, messages: list[dict], *, tools: list[dict] | None = None,
                 tool_choice: str | dict | None = None) -> dict:
        if not messages:
            raise LLMError("messages 不得为空。")
        params: dict[str, Any] = {
            "model": self.config.model, "messages": messages,
            "max_tokens": self.config.max_tokens, "stream": False,
            "extra_body": {"thinking": {"type": "disabled"}},
        }
        if tools:
            params["tools"] = tools
            params["tool_choice"] = tool_choice if tool_choice is not None else "auto"
        elif tool_choice not in (None, "none"):
            raise LLMError("未提供工具列表，不能要求工具调用。")
        try:
            response = self._client.chat.completions.create(**params)
        except Exception as exc:
            # Never print SDK exception payloads, headers, API keys or prompts.
            status = getattr(exc, "status_code", None)
            hints = {401: "API Key 无效或认证失败", 402: "账户余额不足",
                     400: "请求参数或模型配置有误", 429: "请求过于频繁",
                     403: "API 权限不足", 404: "模型或接口不可用"}
            if isinstance(exc, TimeoutError) or type(exc).__name__ == "APITimeoutError":
                raise LLMError("DeepSeek 请求超时，请稍后重试或检查超时配置。") from None
            if type(status) is int and 100 <= status <= 599:
                hint = hints.get(status, "服务端暂时异常" if status >= 500 else "请求失败")
                raise LLMError(f"DeepSeek HTTP {status}：{hint}。") from None
            raise LLMError("DeepSeek 请求失败，请检查网络和超时配置。") from None
        try:
            return self._parse_response(response)
        except LLMError:
            raise
        except Exception:
            raise LLMError("DeepSeek 返回结构无效，请稍后重试。") from None

    @staticmethod
    def _parse_response(response) -> dict:
        if not getattr(response, "choices", None):
            raise LLMError("DeepSeek 未返回有效 choices。")
        choice = response.choices[0]
        if choice.finish_reason not in ("stop", "tool_calls"):
            raise LLMError("DeepSeek 返回未完成，请检查模型输出限制或稍后重试。")
        msg = choice.message
        tool_calls = []
        for call in (msg.tool_calls or []):
            tool_calls.append({"id": call.id, "type": "function", "function": {
                "name": call.function.name, "arguments": call.function.arguments}})
        if not tool_calls and not (msg.content or "").strip():
            raise LLMError("DeepSeek 未返回答案或工具调用。")
        if choice.finish_reason == "tool_calls" and not tool_calls:
            raise LLMError("DeepSeek 声明工具调用，但未返回工具参数。")
        if tool_calls and choice.finish_reason != "tool_calls":
            raise LLMError("DeepSeek 工具调用结束状态不一致。")
        message = {"role": "assistant", "content": msg.content}
        if tool_calls:
            message["tool_calls"] = tool_calls
        usage = getattr(response, "usage", None)
        return {"message": message, "finish_reason": choice.finish_reason,
                "usage": {name: getattr(usage, name, None) for name in
                          ("prompt_tokens", "completion_tokens", "total_tokens")}}

    def close(self) -> None:
        self._client.close()
