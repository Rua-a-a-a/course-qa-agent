"""DeepSeek chat-completions adapter for the course QA Agent."""
from .client import LLMClient, LLMConfig, LLMError, load_config

__all__ = ["LLMClient", "LLMConfig", "LLMError", "load_config"]
