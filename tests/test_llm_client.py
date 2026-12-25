from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase, mock

from app.llm import LLMClient, LLMConfig, LLMError, load_config


def response(content=None, calls=None, finish="stop"):
    return NS(choices=[NS(finish_reason=finish, message=NS(content=content, tool_calls=calls))],
              usage=NS(prompt_tokens=10, completion_tokens=5, total_tokens=15))


class LLMClientTests(TestCase):
    def setUp(self):
        self.sdk = mock.Mock()
        self.client = LLMClient(LLMConfig(api_key="test-placeholder"), client=self.sdk)
        self.create = self.sdk.chat.completions.create

    def test_empty_key(self):
        with TemporaryDirectory() as tmp, mock.patch.dict("os.environ", {}, clear=True):
            path = Path(tmp) / ".env"
            path.write_text("DEEPSEEK_API_KEY=\n", encoding="utf-8")
            with self.assertRaises(LLMError):
                load_config(path)

    def test_env_loading_and_key_redaction(self):
        with TemporaryDirectory() as tmp, mock.patch.dict("os.environ", {}, clear=True):
            path = Path(tmp) / ".env"
            path.write_text("DEEPSEEK_API_KEY=example-secret\nDEEPSEEK_MODEL=deepseek-v4-pro\n", encoding="utf-8")
            config = load_config(path)
            self.assertEqual(config.model, "deepseek-v4-pro")
            self.assertNotIn("example-secret", repr(config))

    def test_official_url_only(self):
        with self.assertRaises(LLMError):
            LLMConfig(api_key="dummy", base_url="https://example.com")

    def test_chat_request_and_usage(self):
        self.create.return_value = response("软件工程是一门工程学科。")
        r = self.client.complete([{"role": "user", "content": "什么是软件工程？"}])
        self.assertEqual(r["usage"]["total_tokens"], 15)
        self.assertEqual(r["message"]["role"], "assistant")
        args = self.create.call_args.kwargs
        self.assertEqual(args["model"], "deepseek-flash")
        self.assertEqual(args["extra_body"], {"thinking": {"type": "disabled"}})
        self.assertFalse(args["stream"])
        self.assertNotIn("temperature", args)

    def test_tool_message_round_trip(self):
        call = NS(id="call_1", function=NS(name="calculator", arguments='{"a":3,"b":6}'))
        self.create.side_effect = [response(calls=[call], finish="tool_calls"), response("18")]
        tools = [{"type": "function", "function": {"name": "calculator"}}]
        msgs = [{"role": "user", "content": "3×6"}]
        first = self.client.complete(msgs, tools=tools)
        msgs += [first["message"], {"role": "tool", "tool_call_id": "call_1", "content": "18"}]
        second = self.client.complete(msgs, tools=tools, tool_choice="none")
        self.assertEqual(second["message"]["content"], "18")
        self.assertEqual(self.create.call_args.kwargs["messages"][-1]["tool_call_id"], "call_1")
        self.assertEqual(self.create.call_args.kwargs["tool_choice"], "none")

    def test_error_redaction(self):
        self.create.side_effect = RuntimeError("test-placeholder private body")
        with self.assertRaises(LLMError) as cm:
            self.client.complete([{"role": "user", "content": "test"}])
        self.assertNotIn("test-placeholder", str(cm.exception))

    def test_incomplete_response(self):
        self.create.return_value = response("partial", finish="length")
        with self.assertRaises(LLMError):
            self.client.complete([{"role": "user", "content": "test"}])

    def test_invalid_tool_choice(self):
        with self.assertRaises(LLMError):
            self.client.complete([{"role": "user", "content": "test"}], tool_choice="required")
        self.create.assert_not_called()
