from __future__ import annotations

import json
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from companion_memory.server import (
    CompanionHandler,
    ServerState,
    make_server,
)

from tests.support import make_home


class ServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = make_home(self)
        self.state = ServerState(
            home=self.home, mock=True, consolidate_every=2
        )
        self._log_patch = mock.patch.object(
            CompanionHandler, "log_message", lambda *args, **kwargs: None
        )
        self._log_patch.start()
        self.addCleanup(self._log_patch.stop)
        self.httpd = make_server(self.state, host="127.0.0.1", port=0)
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True
        )
        self.thread.start()

        def shutdown() -> None:
            self.httpd.shutdown()
            self.thread.join(timeout=5)
            self.httpd.server_close()

        self.addCleanup(shutdown)
        host, port = self.httpd.server_address[:2]
        self.base = f"http://127.0.0.1:{port}"

    def _request(
        self,
        path: str,
        *,
        method: str = "GET",
        payload: object | None = None,
        raw_body: bytes | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], str]:
        data = None
        headers: dict[str, str] = {}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif raw_body is not None:
            data = raw_body
            headers["Content-Type"] = "application/json"
        if extra_headers:
            headers.update(extra_headers)
        request = urllib.request.Request(
            self.base + path, data=data, method=method, headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return (
                    response.status,
                    dict(response.headers),
                    response.read().decode("utf-8"),
                )
        except urllib.error.HTTPError as exc:
            return (
                exc.code,
                dict(exc.headers),
                exc.read().decode("utf-8", errors="replace"),
            )

    def test_index_html_and_state_endpoint(self) -> None:
        status, headers, body = self._request("/")
        self.assertEqual(status, 200)
        self.assertTrue(headers.get("Content-Type", "").startswith("text/html"))
        for text in ("记忆", "MEMORY.md", "立即整理", "发送"):
            self.assertIn(text, body)

        status, headers, body = self._request("/api/state")
        self.assertEqual(status, 200)
        self.assertTrue(headers.get("Content-Type", "").startswith("application/json"))
        state = json.loads(body)
        self.assertEqual(state["name"], "小满")
        self.assertTrue(state["mock"])
        self.assertEqual(state["consolidate_every"], 2)
        self.assertEqual(state["turns_since_consolidate"], 0)
        self.assertIn("团子", state["memory_index"])
        self.assertEqual(state["topics"][0]["path"], "memory/notes.md")
        self.assertIn("橘猫", state["topics"][0]["content"])
        self.assertIn("想要", state["wants"])
        self.assertEqual(state["journal"][0]["date"], "2026-01-01")
        self.assertEqual(state["messages"], [])

    def test_post_chat_and_auto_consolidation(self) -> None:
        status, _, body = self._request(
            "/chat",
            method="POST",
            payload={"message": "今天团子又趴在键盘上了"},
        )
        self.assertEqual(status, 200)
        first = json.loads(body)
        self.assertIn("今天团子又趴在键盘上了", first["reply"])
        self.assertFalse(first["consolidated"])
        self.assertEqual(first["selected_memory"], ["memory/notes.md"])
        self.assertEqual(first["turns_since_consolidate"], 1)
        self.assertEqual(len(self.home.read_recent_messages(10)), 2)

        status, _, body = self._request(
            "/chat",
            method="POST",
            payload={"message": "最近在学手冲咖啡"},
        )
        self.assertEqual(status, 200)
        second = json.loads(body)
        self.assertTrue(second["consolidated"])
        self.assertEqual(second["turns_since_consolidate"], 0)
        self.assertEqual(
            second["applied"]["files_written"], ["memory/notes.md"]
        )
        self.assertEqual(second["applied"]["journal_file"] is not None, True)

        status, _, body = self._request("/api/state")
        self.assertEqual(status, 200)
        state = json.loads(body)
        self.assertEqual(len(state["messages"]), 4)
        self.assertEqual(state["turns_since_consolidate"], 0)
        self.assertIn("手冲咖啡", state["memory_index"])
        self.assertIn("## 最近提到", state["topics"][0]["content"])
        self.assertTrue(
            any("手冲咖啡" in entry["content"] for entry in state["journal"])
        )
        self.assertEqual(len(self.home.read_recent_messages(100)), 4)

    def test_manual_consolidate_endpoint(self) -> None:
        status, _, _ = self._request(
            "/chat",
            method="POST",
            payload={"message": "今天团子打翻了水杯"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.home.turns_since_consolidate(), 1)
        status, _, body = self._request(
            "/consolidate", method="POST", payload={}
        )
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertTrue(result["ok"])
        self.assertEqual(
            result["applied"]["files_written"], ["memory/notes.md"]
        )
        self.assertEqual(self.home.turns_since_consolidate(), 0)
        self.assertIn("水杯", self.home.read_memory_index())

    def test_bad_requests_and_unknown_routes(self) -> None:
        status, _, body = self._request(
            "/chat", method="POST", raw_body=b"not json"
        )
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(body))

        for payload in ({"message": "   "}, {"message": 123}, {"message": ""}):
            status, _, body = self._request(
                "/chat", method="POST", payload=payload
            )
            self.assertEqual(status, 400, payload)
            self.assertIn("error", json.loads(body))

        status, _, body = self._request(
            "/consolidate", method="POST", raw_body=b""
        )
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(body))

        status, _, body = self._request("/nope")
        self.assertEqual(status, 404)
        self.assertIn("error", json.loads(body))

        status, _, body = self._request(
            "/nope", method="POST", payload={}
        )
        self.assertEqual(status, 404)
        self.assertIn("error", json.loads(body))

        self.assertEqual(self.home.read_recent_messages(), [])

    def test_consolidate_without_dialogue_returns_400(self) -> None:
        status, _, body = self._request(
            "/consolidate", method="POST", payload={}
        )
        self.assertEqual(status, 400)
        self.assertIn("最近没有对话可整理", json.loads(body)["error"])
        self.assertEqual(self.home.read_recent_messages(), [])

    def _raw_request(
        self,
        path: str,
        data: bytes,
        headers: dict[str, str],
    ) -> tuple[int, dict[str, str], str]:
        request = urllib.request.Request(
            self.base + path, data=data, method="POST", headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return (
                    response.status,
                    dict(response.headers),
                    response.read().decode("utf-8"),
                )
        except urllib.error.HTTPError as exc:
            return (
                exc.code,
                dict(exc.headers),
                exc.read().decode("utf-8", errors="replace"),
            )

    def test_csrf_rejects_non_json_content_type(self) -> None:
        body = json.dumps({"message": "from a cross-site page"}).encode("utf-8")
        status, _, _ = self._raw_request(
            "/chat", body, {"Content-Type": "text/plain"}
        )
        self.assertEqual(status, 415)
        status, _, _ = self._raw_request("/consolidate", b"{}", {})
        self.assertEqual(status, 415)
        self.assertEqual(self.home.read_recent_messages(), [])

    def test_csrf_rejects_foreign_origin_but_allows_same_origin(self) -> None:
        body = json.dumps({"message": "hi"}).encode("utf-8")
        status, _, _ = self._raw_request(
            "/chat",
            body,
            {"Content-Type": "application/json", "Origin": "https://evil.example"},
        )
        self.assertEqual(status, 403)
        status, _, _ = self._raw_request(
            "/chat",
            body,
            {"Content-Type": "application/json", "Origin": "null"},
        )
        self.assertEqual(status, 403)
        self.assertEqual(self.home.read_recent_messages(), [])

        status, _, payload = self._raw_request(
            "/chat",
            body,
            {"Content-Type": "application/json", "Origin": self.base},
        )
        self.assertEqual(status, 200)
        self.assertIn("hi", json.loads(payload)["reply"])

    def test_dns_rebinding_host_header_is_rejected(self) -> None:
        status, _, body = self._request(
            "/api/state", extra_headers={"Host": "evil.example"}
        )
        self.assertEqual(status, 403)
        self.assertIn("error", json.loads(body))
        status, _, _ = self._raw_request(
            "/chat",
            json.dumps({"message": "hi"}).encode("utf-8"),
            {"Content-Type": "application/json", "Host": "evil.example:8000"},
        )
        self.assertEqual(status, 403)
        self.assertEqual(self.home.read_recent_messages(), [])


if __name__ == "__main__":
    unittest.main()
