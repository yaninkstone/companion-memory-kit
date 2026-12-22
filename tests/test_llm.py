from __future__ import annotations

import io
import json
import unittest
import urllib.error
from unittest import mock

from companion_memory import llm
from companion_memory.llm import (
    LLMConfig,
    LLMError,
    MissingAPIKeyError,
    ResponseParseError,
    build_chat_body,
    chat_completions_url,
    complete,
    mock_response,
    parse_json_object,
)


class FakeResponse:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> bool:
        return False

    def read(self) -> bytes:
        return self.payload


class LLMConfigAndUrlTests(unittest.TestCase):
    def test_config_defaults_and_env_override(self) -> None:
        cfg = LLMConfig.from_env({})
        self.assertEqual(cfg.base_url, llm.DEFAULT_BASE_URL)
        self.assertEqual(cfg.api_key, "")
        self.assertEqual(cfg.model, llm.DEFAULT_MODEL)
        cfg = LLMConfig.from_env(
            {
                "OPENAI_BASE_URL": " https://api.deepseek.com/v1/ ",
                "OPENAI_API_KEY": " sk-test ",
                "OPENAI_MODEL": " deepseek-chat ",
            }
        )
        self.assertEqual(cfg.base_url, "https://api.deepseek.com/v1/")
        self.assertEqual(cfg.api_key, "sk-test")
        self.assertEqual(cfg.model, "deepseek-chat")
        cfg = LLMConfig.from_env(
            {"OPENAI_BASE_URL": "  ", "OPENAI_API_KEY": "  ", "OPENAI_MODEL": " "}
        )
        self.assertEqual(cfg.base_url, llm.DEFAULT_BASE_URL)
        self.assertEqual(cfg.api_key, "")
        self.assertEqual(cfg.model, llm.DEFAULT_MODEL)

    def test_chat_completions_url(self) -> None:
        self.assertEqual(
            chat_completions_url("https://api.openai.com/v1"),
            "https://api.openai.com/v1/chat/completions",
        )
        self.assertEqual(
            chat_completions_url("https://api.openai.com/v1/"),
            "https://api.openai.com/v1/chat/completions",
        )
        self.assertEqual(
            chat_completions_url("https://example.test/v1/chat/completions"),
            "https://example.test/v1/chat/completions",
        )
        self.assertEqual(
            chat_completions_url(""),
            "https://api.openai.com/v1/chat/completions",
        )

    def test_build_chat_body(self) -> None:
        body = build_chat_body(
            "model-x", [{"role": "user", "content": "hi"}], temperature=0.2
        )
        self.assertEqual(body["model"], "model-x")
        self.assertEqual(body["messages"], [{"role": "user", "content": "hi"}])
        self.assertEqual(body["temperature"], 0.2)


class LLMRequestTests(unittest.TestCase):
    def test_missing_key_raises_without_calling_network(self) -> None:
        with mock.patch("companion_memory.llm.urllib.request.urlopen") as mocked:
            with self.assertRaises(MissingAPIKeyError):
                complete(
                    [{"role": "user", "content": "hi"}],
                    env={},
                )
        mocked.assert_not_called()

    def test_mock_mode_never_calls_network(self) -> None:
        with mock.patch("companion_memory.llm.urllib.request.urlopen") as mocked:
            reply = complete(
                [{"role": "user", "content": "hi"}],
                mock=True,
                env={},
                mock_kind="chat",
                mock_context={"message": "你好"},
            )
        mocked.assert_not_called()
        self.assertIn("你好", reply)
        self.assertEqual(reply, mock_response("chat", {"message": "你好"}))

    def test_openai_compatible_request_shape_and_response(self) -> None:
        payload = json.dumps(
            {"choices": [{"message": {"role": "assistant", "content": " hi "}}]}
        ).encode("utf-8")
        config = LLMConfig(
            base_url="https://api.deepseek.com/v1/",
            api_key="sk-test",
            model="deepseek-chat",
        )
        with mock.patch(
            "companion_memory.llm.urllib.request.urlopen",
            return_value=FakeResponse(payload),
        ) as mocked:
            reply = complete(
                [
                    {"role": "system", "content": "sys"},
                    {"role": "user", "content": "你好"},
                ],
                config=config,
                temperature=0.5,
            )
        self.assertEqual(reply, "hi")
        mocked.assert_called_once()
        request = mocked.call_args.args[0]
        self.assertEqual(
            request.full_url, "https://api.deepseek.com/v1/chat/completions"
        )
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "Bearer sk-test")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["model"], "deepseek-chat")
        self.assertEqual(body["temperature"], 0.5)
        self.assertEqual(
            body["messages"],
            [
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "你好"},
            ],
        )
        self.assertEqual(mocked.call_args.kwargs["timeout"], config.timeout)

    def test_http_error_is_wrapped_without_leaking_key(self) -> None:
        error = urllib.error.HTTPError(
            "https://example.test/v1/chat/completions",
            401,
            "Unauthorized",
            hdrs=None,  # type: ignore[arg-type]
            fp=io.BytesIO(b'{"error": "bad key"}'),
        )
        config = LLMConfig(api_key="sk-secret-value")
        with mock.patch(
            "companion_memory.llm.urllib.request.urlopen", side_effect=error
        ):
            with self.assertRaises(LLMError) as ctx:
                complete([{"role": "user", "content": "hi"}], config=config)
        message = str(ctx.exception)
        self.assertIn("HTTP 401", message)
        self.assertIn("bad key", message)
        self.assertNotIn("sk-secret-value", message)

    def test_url_error_is_wrapped(self) -> None:
        with mock.patch(
            "companion_memory.llm.urllib.request.urlopen",
            side_effect=urllib.error.URLError("no route"),
        ):
            with self.assertRaises(LLMError) as ctx:
                complete(
                    [{"role": "user", "content": "hi"}],
                    config=LLMConfig(api_key="sk-x"),
                )
        self.assertIn("无法连接 LLM API", str(ctx.exception))

    def test_malformed_or_empty_response_is_wrapped(self) -> None:
        bad_payloads = [
            b"not json",
            b"{}",
            json.dumps(
                {"choices": [{"message": {"content": "   "}}]}
            ).encode("utf-8"),
            json.dumps({"choices": []}).encode("utf-8"),
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload[:40]):
                with mock.patch(
                    "companion_memory.llm.urllib.request.urlopen",
                    return_value=FakeResponse(payload),
                ):
                    with self.assertRaises(LLMError):
                        complete(
                            [{"role": "user", "content": "hi"}],
                            config=LLMConfig(api_key="sk-x"),
                        )

    def test_empty_messages_raise(self) -> None:
        with self.assertRaises(ValueError):
            complete([], mock=True)
        with self.assertRaises(ValueError):
            complete([{"role": "user"}], mock=True)  # type: ignore[list-item]


class ParseJsonTests(unittest.TestCase):
    def test_parses_plain_fenced_and_prose_wrapped_objects(self) -> None:
        self.assertEqual(parse_json_object('{"a": 1}'), {"a": 1})
        self.assertEqual(
            parse_json_object('```json\n{"a": 2}\n```'), {"a": 2}
        )
        self.assertEqual(parse_json_object('```\n{"a": 3}\n```'), {"a": 3})
        self.assertEqual(
            parse_json_object('结果如下：\n{"a": {"b": 4}}\n谢谢'),
            {"a": {"b": 4}},
        )
        self.assertEqual(parse_json_object('\ufeff  {"a": 5}  '), {"a": 5})

    def test_invalid_outputs_raise_parse_error(self) -> None:
        for text in ["", "   ", "not json", "[]", "[1, 2]", '{"a": 1', "```json\n[]\n```"]:
            with self.subTest(text=text):
                with self.assertRaises(ResponseParseError):
                    parse_json_object(text)
        with self.assertRaises(ResponseParseError):
            parse_json_object(123)  # type: ignore[arg-type]


class MockResponseTests(unittest.TestCase):
    def test_mock_chat_is_deterministic_and_single_line(self) -> None:
        first = mock_response("chat", {"message": "第一行\n第二行"})
        second = mock_response("chat", {"message": "第一行\n第二行"})
        self.assertEqual(first, second)
        self.assertNotIn("\n", first)
        self.assertIn("第一行 第二行", first)
        fallback = mock_response("chat", {})
        self.assertIn("今天过得怎么样", fallback)
        long_message = mock_response("chat", {"message": "很长" * 100})
        self.assertIn("…", long_message)

    def test_mock_consolidate_returns_one_memory_write(self) -> None:
        raw = complete(
            [{"role": "user", "content": "placeholder"}],
            mock=True,
            mock_kind="consolidate",
            mock_context={"last_user_message": "今天团子打翻了水杯"},
        )
        again = complete(
            [{"role": "user", "content": "placeholder"}],
            mock=True,
            mock_kind="consolidate",
            mock_context={"last_user_message": "今天团子打翻了水杯"},
        )
        self.assertEqual(raw, again)
        data = json.loads(raw)
        self.assertEqual(set(data), {"memory_index_lines", "files", "journal"})
        self.assertEqual(len(data["memory_index_lines"]), 1)
        self.assertIn("团子打翻了水杯", data["memory_index_lines"][0])
        self.assertEqual(len(data["files"]), 1)
        self.assertEqual(data["files"][0]["path"], "memory/notes.md")
        self.assertEqual(data["files"][0]["mode"], "append")
        self.assertIn("团子打翻了水杯", data["files"][0]["content"])
        self.assertIsInstance(data["journal"], str)
        self.assertNotIn("\n", data["journal"])
        fallback = json.loads(
            complete(
                [{"role": "user", "content": "x"}],
                mock=True,
                mock_kind="consolidate",
                mock_context={},
            )
        )
        self.assertIn("今天聊了聊近况", fallback["journal"])

    def test_mock_proactive_uses_date_and_memory_snippet(self) -> None:
        first = mock_response(
            "proactive",
            {"today": "2026-01-02", "memory_snippet": "阿澈在做一个像素风解谜游戏"},
        )
        second = mock_response(
            "proactive",
            {"today": "2026-01-02", "memory_snippet": "阿澈在做一个像素风解谜游戏"},
        )
        self.assertEqual(first, second)
        self.assertIn("2026-01-02", first)
        self.assertIn("像素风解谜游戏", first)
        self.assertNotIn("\n", first)
        fallback = mock_response("proactive", {"today": "2026-01-02"})
        self.assertIn("2026-01-02", fallback)
        self.assertIn("最近怎么样", fallback)

    def test_unknown_mock_kind_raises(self) -> None:
        with self.assertRaises(ValueError):
            mock_response("unknown", {})


if __name__ == "__main__":
    unittest.main()
