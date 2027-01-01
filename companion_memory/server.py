"""Local single-page web chat server built on the standard library.

Endpoints:
    GET  /            single-page HTML chat UI with a memory sidebar
    GET  /api/state   JSON snapshot of memory files and recent messages
    POST /chat        {"message": "..."} -> one chat turn
    POST /consolidate manually run consolidation

The server binds to 127.0.0.1 by default. There is no auth, so do not expose
it to an untrusted network.
"""

from __future__ import annotations

import json
import sys
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from . import chat, i18n, memory
from .llm import LLMError

MAX_REQUEST_BYTES = 64 * 1024
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class _RequestRejected(ValueError):
    """Request rejected before reading the body (HTTP status attached)."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class ServerState:
    home: memory.BotHome
    mock: bool = False
    consolidate_every: int = chat.DEFAULT_CONSOLIDATE_EVERY
    recent_limit: int = chat.DEFAULT_RECENT_MESSAGES
    max_topics: int = chat.DEFAULT_MAX_TOPICS
    lang: str | None = None
    non_local_host: bool = False
    lock: threading.Lock = field(
        default_factory=threading.Lock, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        self.lang = i18n.resolve_lang(self.lang)


def _applied_payload(applied: memory.ApplyResult) -> dict[str, Any]:
    return {
        "index_lines_added": list(applied.index_lines_added),
        "files_written": list(applied.files_written),
        "journal_file": applied.journal_file,
        "journal_line": applied.journal_line,
    }


class CompanionHandler(BaseHTTPRequestHandler):
    server_version = "CompanionMemoryKit/0.1"
    state: ServerState

    # -- HTTP helpers ------------------------------------------------------
    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _send_html(self, html: str) -> None:
        self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")

    def _read_json(self) -> dict[str, Any]:
        lang = self.state.lang
        content_type = (
            (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        )
        if content_type != "application/json":
            raise _RequestRejected(
                i18n.t(lang, "server_requires_json"), 415
            )
        origin = self.headers.get("Origin")
        if origin is not None:
            self._check_origin(origin, lang)
        raw_length = self.headers.get("Content-Length")
        try:
            length = int(raw_length) if raw_length else 0
        except ValueError as exc:
            raise ValueError(
                i18n.t(lang, "server_bad_content_length")
            ) from exc
        if length <= 0:
            raise ValueError(i18n.t(lang, "server_empty_body"))
        if length > MAX_REQUEST_BYTES:
            raise ValueError(i18n.t(lang, "server_body_too_large"))
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(i18n.t(lang, "server_body_not_json")) from exc
        if not isinstance(data, dict):
            raise ValueError(i18n.t(lang, "server_body_not_object"))
        return data

    def _check_origin(self, origin: str, lang: str | None) -> None:
        """Reject cross-site browser requests (CSRF / DNS rebinding on localhost)."""
        parsed = urlsplit(origin)
        request_host = (self.headers.get("Host") or "").strip().lower()
        if (
            parsed.scheme.lower() != "http"
            or not request_host
            or parsed.netloc.lower() != request_host
        ):
            raise _RequestRejected(
                i18n.t(lang, "server_origin_rejected"), 403
            )
        hostname = (parsed.hostname or "").lower()
        if not self.state.non_local_host and hostname not in _LOOPBACK_HOSTS:
            raise _RequestRejected(
                i18n.t(lang, "server_origin_rejected"), 403
            )

    def _host_allowed(self) -> bool:
        """Reject non-loopback Host headers (DNS rebinding) when bound locally."""
        if self.state.non_local_host:
            return True
        raw = (self.headers.get("Host") or "").strip().lower()
        if not raw:
            return True
        if raw.startswith("["):
            end = raw.find("]")
            hostname = raw[1:end] if end > 0 else raw
        else:
            hostname = raw.split(":", 1)[0]
        return hostname in _LOOPBACK_HOSTS

    def _state_payload(self) -> dict[str, Any]:
        state = self.state
        store = state.home
        lang = state.lang
        return {
            "name": memory.character_name(store, lang=lang),
            "mock": state.mock,
            "consolidate_every": state.consolidate_every,
            "recent_limit": state.recent_limit,
            "turns_since_consolidate": store.turns_since_consolidate(),
            "memory_index": store.read_memory_index(),
            "topics": [
                {"path": rel_path, "content": store.read_topic(rel_path, lang=lang)}
                for rel_path in store.list_topic_paths()
            ],
            "wants": store.read_wants(),
            "journal": [
                {"date": entry_day, "content": text}
                for entry_day, text in store.recent_journal(2)
            ],
            "messages": store.read_recent_messages(state.recent_limit),
            "lang": lang,
        }

    # -- routes ------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 (http.server API)
        if not self._host_allowed():
            self._send_json(
                {"error": i18n.t(self.state.lang, "server_host_rejected")}, 403
            )
            return
        path = urlsplit(self.path).path
        if path in ("/", "/index.html"):
            self._send_html(
                PAGE_HTML_EN if self.state.lang == "en" else PAGE_HTML
            )
        elif path == "/api/state":
            try:
                self._send_json(self._state_payload())
            except Exception as exc:  # pragma: no cover - defensive
                print(f"[server] state error: {exc}", file=sys.stderr)
                self._send_json(
                    {"error": i18n.t(self.state.lang, "server_state_error")},
                    500,
                )
        elif path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
        else:
            self._send_json({"error": "not found"}, 404)

    def do_POST(self) -> None:  # noqa: N802 (http.server API)
        if not self._host_allowed():
            self._send_json(
                {"error": i18n.t(self.state.lang, "server_host_rejected")}, 403
            )
            return
        path = urlsplit(self.path).path
        if path == "/chat":
            self._handle_chat()
        elif path == "/consolidate":
            self._handle_consolidate()
        else:
            self._send_json({"error": "not found"}, 404)

    def _handle_chat(self) -> None:
        state = self.state
        lang = state.lang
        try:
            data = self._read_json()
            message = data.get("message")
            if not isinstance(message, str) or not message.strip():
                raise ValueError(i18n.t(lang, "server_bad_message"))
            if len(message.strip()) > chat.MAX_USER_MESSAGE_CHARS:
                raise ValueError(
                    i18n.t(
                        lang,
                        "server_message_too_long",
                        max=chat.MAX_USER_MESSAGE_CHARS,
                    )
                )
        except _RequestRejected as exc:
            self._send_json({"error": str(exc)}, exc.status)
            return
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        try:
            with state.lock:
                result = chat.run_turn(
                    state.home,
                    message,
                    mock=state.mock,
                    consolidate_every=state.consolidate_every,
                    recent_limit=state.recent_limit,
                    max_topics=state.max_topics,
                    lang=lang,
                )
        except LLMError as exc:
            self._send_json({"error": str(exc)}, 502)
            return
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        except Exception as exc:  # pragma: no cover - defensive
            print(f"[server] chat error: {exc}", file=sys.stderr)
            self._send_json(
                {"error": i18n.t(lang, "server_internal_error")}, 500
            )
            return
        payload: dict[str, Any] = {
            "reply": result.reply,
            "selected_memory": list(result.selected_memory),
            "consolidated": result.consolidated,
            "consolidation_error": result.consolidation_error,
            "turns_since_consolidate": result.turns_since_consolidate,
        }
        if result.applied is not None:
            payload["applied"] = _applied_payload(result.applied)
        self._send_json(payload)

    def _handle_consolidate(self) -> None:
        state = self.state
        lang = state.lang
        try:
            self._read_json()
        except _RequestRejected as exc:
            self._send_json({"error": str(exc)}, exc.status)
            return
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        try:
            with state.lock:
                applied = chat.consolidate_and_reset(
                    state.home,
                    mock=state.mock,
                    recent_limit=state.recent_limit,
                    lang=lang,
                )
        except LLMError as exc:
            self._send_json({"error": str(exc)}, 502)
            return
        except (memory.ConsolidationError, ValueError) as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        except Exception as exc:  # pragma: no cover - defensive
            print(f"[server] consolidate error: {exc}", file=sys.stderr)
            self._send_json(
                {"error": i18n.t(lang, "server_internal_error")}, 500
            )
            return
        self._send_json({"ok": True, "applied": _applied_payload(applied)})

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        print(f"[http] {self.address_string()} {format % args}", file=sys.stderr)


class _CompanionHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_server(
    state: ServerState, host: str = "127.0.0.1", port: int = 8000
) -> ThreadingHTTPServer:
    """Create (but do not start) the HTTP server, useful for tests."""
    state.non_local_host = host.strip().lower() not in _LOOPBACK_HOSTS
    handler = type("BoundCompanionHandler", (CompanionHandler,), {"state": state})
    return _CompanionHTTPServer((host, port), handler)


def serve(
    state: ServerState, host: str = "127.0.0.1", port: int = 8000
) -> None:
    lang = i18n.resolve_lang(state.lang)
    httpd = make_server(state, host=host, port=port)
    actual_host, actual_port = httpd.server_address[:2]
    print(
        i18n.t(
            lang,
            "server_started",
            host=actual_host,
            port=actual_port,
            mock=state.mock,
        ),
        flush=True,
    )
    if actual_host not in ("127.0.0.1", "localhost", "::1"):
        print(
            i18n.t(lang, "server_exposure_warning"),
            file=sys.stderr,
            flush=True,
        )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print(i18n.t(lang, "server_stopped"), flush=True)
    finally:
        httpd.server_close()


PAGE_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>companion-memory-kit</title>
<style>
:root {
  color-scheme: light;
  --bg: #f5f3ef;
  --panel: #fffdf9;
  --ink: #2b2a27;
  --muted: #78736a;
  --line: #e4ded3;
  --accent: #5b6b4f;
  --user: #dfe8d8;
  --bot: #f1eee8;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: -apple-system, "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif;
  background: var(--bg);
  color: var(--ink);
}
header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 14px 22px;
  border-bottom: 1px solid var(--line);
  background: var(--panel);
}
h1 { margin: 0; font-size: 18px; }
.sub { margin: 2px 0 0; color: var(--muted); font-size: 12px; }
.badge {
  background: #efe3c8;
  color: #6b5526;
  border-radius: 999px;
  padding: 3px 10px;
  font-size: 12px;
  white-space: nowrap;
}
.hidden { display: none; }
main {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  gap: 16px;
  max-width: 1180px;
  margin: 0 auto;
  padding: 16px;
  height: calc(100vh - 68px);
}
.chat, .sidebar {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 12px;
  min-height: 0;
}
.chat { display: flex; flex-direction: column; }
.messages {
  flex: 1;
  overflow-y: auto;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.msg { display: flex; }
.msg.user { justify-content: flex-end; }
.bubble {
  max-width: 78%;
  padding: 9px 12px;
  border-radius: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 14px;
}
.msg.user .bubble { background: var(--user); border-bottom-right-radius: 4px; }
.msg.assistant .bubble { background: var(--bot); border-bottom-left-radius: 4px; }
.composer {
  display: flex;
  gap: 8px;
  padding: 12px;
  border-top: 1px solid var(--line);
}
.composer input {
  flex: 1;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  font: inherit;
  background: #fff;
}
button {
  font: inherit;
  padding: 9px 14px;
  border: 1px solid var(--accent);
  border-radius: 8px;
  background: var(--accent);
  color: #fff;
  cursor: pointer;
}
button:disabled { opacity: .55; cursor: default; }
.status {
  min-height: 22px;
  padding: 0 14px 10px;
  color: var(--muted);
  font-size: 12px;
}
.sidebar { overflow-y: auto; padding: 14px; }
.side-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.side-head h2 { font-size: 15px; margin: 0; }
.side-head button { background: #fff; color: var(--accent); padding: 5px 10px; font-size: 12px; }
.hint { color: var(--muted); font-size: 12px; margin: 8px 0 12px; }
details { border-top: 1px solid var(--line); padding: 9px 0; }
summary { cursor: pointer; font-size: 13px; font-weight: 600; }
pre {
  white-space: pre-wrap;
  word-break: break-word;
  font-family: inherit;
  font-size: 12.5px;
  line-height: 1.6;
  margin: 8px 0 0;
  color: #444;
}
.sidebar h3 { font-size: 12px; color: var(--muted); margin: 10px 0 0; }
@media (max-width: 820px) {
  main { grid-template-columns: 1fr; height: auto; }
  .chat { min-height: 65vh; }
  .sidebar { max-height: none; }
}
</style>
</head>
<body>
<header>
  <div>
    <h1 id="title">companion-memory-kit</h1>
    <p class="sub" id="subtitle">文件式长记忆陪伴 bot 的最小示例</p>
  </div>
  <span id="mock-badge" class="badge hidden">mock 模式</span>
</header>
<main>
  <section class="chat">
    <div id="messages" class="messages" aria-live="polite"></div>
    <form id="chat-form" class="composer">
      <input id="input" type="text" maxlength="4000" placeholder="说点什么……" autocomplete="off" required>
      <button id="send" type="submit">发送</button>
    </form>
    <div id="status" class="status"></div>
  </section>
  <aside class="sidebar">
    <div class="side-head">
      <h2>记忆</h2>
      <button id="consolidate" type="button">立即整理</button>
    </div>
    <p id="memory-status" class="hint"></p>
    <details open>
      <summary>MEMORY.md 记忆索引</summary>
      <pre id="memory-index"></pre>
    </details>
    <details>
      <summary>memory/ 主题文件</summary>
      <div id="topics"></div>
    </details>
    <details>
      <summary>notes/wants.md</summary>
      <pre id="wants"></pre>
    </details>
    <details>
      <summary>journal/ 最近日记</summary>
      <div id="journal"></div>
    </details>
  </aside>
</main>
<script>
(function () {
  "use strict";
  var byId = function (id) { return document.getElementById(id); };
  var busy = false;

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function messageNode(role, content) {
    var wrap = el("div", "msg " + role);
    wrap.appendChild(el("div", "bubble", content));
    return wrap;
  }

  function renderMessages(messages) {
    var box = byId("messages");
    box.replaceChildren();
    messages.forEach(function (item) {
      box.appendChild(messageNode(item.role, item.content));
    });
    box.scrollTop = box.scrollHeight;
  }

  function appendMessage(role, content) {
    var box = byId("messages");
    box.appendChild(messageNode(role, content));
    box.scrollTop = box.scrollHeight;
  }

  async function refresh() {
    var res = await fetch("/api/state");
    if (!res.ok) throw new Error("无法读取状态");
    var state = await res.json();
    document.title = state.name + " · companion-memory-kit";
    byId("title").textContent = state.name;
    byId("subtitle").textContent =
      "文件式长记忆陪伴 bot · " +
      (state.mock ? "mock 模式（未调用真实模型）" : "已连接真实模型");
    byId("mock-badge").classList.toggle("hidden", !state.mock);
    byId("memory-index").textContent = state.memory_index.trim() || "（空）";
    var topics = byId("topics");
    topics.replaceChildren();
    state.topics.forEach(function (topic) {
      var details = el("details");
      details.appendChild(el("summary", "", topic.path));
      details.appendChild(el("pre", "", topic.content.trim() || "（空）"));
      topics.appendChild(details);
    });
    byId("wants").textContent = state.wants.trim() || "（空）";
    var journal = byId("journal");
    journal.replaceChildren();
    state.journal.forEach(function (entry) {
      journal.appendChild(el("h3", "", entry.date));
      journal.appendChild(el("pre", "", entry.content.trim()));
    });
    if (state.consolidate_every > 0) {
      var remaining = Math.max(0, state.consolidate_every - state.turns_since_consolidate);
      byId("memory-status").textContent =
        "距下次自动整理还有 " + remaining + " 轮（每 " + state.consolidate_every + " 轮）。";
    } else {
      byId("memory-status").textContent = "已关闭自动整理，可手动点击「立即整理」。";
    }
    return state;
  }

  async function load() {
    try {
      var state = await refresh();
      renderMessages(state.messages);
      byId("status").textContent = state.mock
        ? "当前为 mock 模式，回复与记忆写入均为确定性示例。"
        : "已就绪。";
    } catch (err) {
      byId("status").textContent = "加载失败：" + err.message;
    }
  }

  byId("chat-form").addEventListener("submit", async function (event) {
    event.preventDefault();
    if (busy) return;
    var input = byId("input");
    var message = input.value.trim();
    if (!message) return;
    busy = true;
    byId("send").disabled = true;
    input.disabled = true;
    appendMessage("user", message);
    input.value = "";
    byId("status").textContent = "对方正在输入……";
    try {
      var res = await fetch("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: message })
      });
      var data = await res.json();
      if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
      appendMessage("assistant", data.reply);
      var note = "";
      if (data.consolidated) note = "已自动整理记忆。";
      else if (data.consolidation_error) note = "整理记忆失败：" + data.consolidation_error;
      byId("status").textContent = note || "已回复。";
      await refresh();
    } catch (err) {
      byId("status").textContent = "发送失败：" + err.message;
    } finally {
      busy = false;
      byId("send").disabled = false;
      input.disabled = false;
      input.focus();
    }
  });

  byId("consolidate").addEventListener("click", async function () {
    if (busy) return;
    busy = true;
    byId("consolidate").disabled = true;
    byId("status").textContent = "正在整理记忆……";
    try {
      var res = await fetch("/consolidate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}"
      });
      var data = await res.json();
      if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
      var applied = data.applied || {};
      var parts = [];
      if (applied.index_lines_added && applied.index_lines_added.length) {
        parts.push("索引 +" + applied.index_lines_added.length + " 行");
      }
      if (applied.files_written && applied.files_written.length) {
        parts.push("文件 " + applied.files_written.join("、"));
      }
      if (applied.journal_file) parts.push("日记 " + applied.journal_file);
      byId("status").textContent =
        "记忆已整理" + (parts.length ? "：" + parts.join("；") : "。");
      await refresh();
    } catch (err) {
      byId("status").textContent = "整理失败：" + err.message;
    } finally {
      busy = false;
      byId("consolidate").disabled = false;
    }
  });

  load();
})();
</script>
</body>
</html>
"""

PAGE_HTML_EN = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>companion-memory-kit</title>
<style>
:root {
  color-scheme: light;
  --bg: #f5f3ef;
  --panel: #fffdf9;
  --ink: #2b2a27;
  --muted: #78736a;
  --line: #e4ded3;
  --accent: #5b6b4f;
  --user: #dfe8d8;
  --bot: #f1eee8;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: -apple-system, "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif;
  background: var(--bg);
  color: var(--ink);
}
header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 14px 22px;
  border-bottom: 1px solid var(--line);
  background: var(--panel);
}
h1 { margin: 0; font-size: 18px; }
.sub { margin: 2px 0 0; color: var(--muted); font-size: 12px; }
.badge {
  background: #efe3c8;
  color: #6b5526;
  border-radius: 999px;
  padding: 3px 10px;
  font-size: 12px;
  white-space: nowrap;
}
.hidden { display: none; }
main {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  gap: 16px;
  max-width: 1180px;
  margin: 0 auto;
  padding: 16px;
  height: calc(100vh - 68px);
}
.chat, .sidebar {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 12px;
  min-height: 0;
}
.chat { display: flex; flex-direction: column; }
.messages {
  flex: 1;
  overflow-y: auto;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.msg { display: flex; }
.msg.user { justify-content: flex-end; }
.bubble {
  max-width: 78%;
  padding: 9px 12px;
  border-radius: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 14px;
}
.msg.user .bubble { background: var(--user); border-bottom-right-radius: 4px; }
.msg.assistant .bubble { background: var(--bot); border-bottom-left-radius: 4px; }
.composer {
  display: flex;
  gap: 8px;
  padding: 12px;
  border-top: 1px solid var(--line);
}
.composer input {
  flex: 1;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  font: inherit;
  background: #fff;
}
button {
  font: inherit;
  padding: 9px 14px;
  border: 1px solid var(--accent);
  border-radius: 8px;
  background: var(--accent);
  color: #fff;
  cursor: pointer;
}
button:disabled { opacity: .55; cursor: default; }
.status {
  min-height: 22px;
  padding: 0 14px 10px;
  color: var(--muted);
  font-size: 12px;
}
.sidebar { overflow-y: auto; padding: 14px; }
.side-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.side-head h2 { font-size: 15px; margin: 0; }
.side-head button { background: #fff; color: var(--accent); padding: 5px 10px; font-size: 12px; }
.hint { color: var(--muted); font-size: 12px; margin: 8px 0 12px; }
details { border-top: 1px solid var(--line); padding: 9px 0; }
summary { cursor: pointer; font-size: 13px; font-weight: 600; }
pre {
  white-space: pre-wrap;
  word-break: break-word;
  font-family: inherit;
  font-size: 12.5px;
  line-height: 1.6;
  margin: 8px 0 0;
  color: #444;
}
.sidebar h3 { font-size: 12px; color: var(--muted); margin: 10px 0 0; }
@media (max-width: 820px) {
  main { grid-template-columns: 1fr; height: auto; }
  .chat { min-height: 65vh; }
  .sidebar { max-height: none; }
}
</style>
</head>
<body>
<header>
  <div>
    <h1 id="title">companion-memory-kit</h1>
    <p class="sub" id="subtitle">A minimal long-memory companion bot with file-based memory</p>
  </div>
  <span id="mock-badge" class="badge hidden">mock mode</span>
</header>
<main>
  <section class="chat">
    <div id="messages" class="messages" aria-live="polite"></div>
    <form id="chat-form" class="composer">
      <input id="input" type="text" maxlength="4000" placeholder="Say something..." autocomplete="off" required>
      <button id="send" type="submit">Send</button>
    </form>
    <div id="status" class="status"></div>
  </section>
  <aside class="sidebar">
    <div class="side-head">
      <h2>Memory</h2>
      <button id="consolidate" type="button">Consolidate now</button>
    </div>
    <p id="memory-status" class="hint"></p>
    <details open>
      <summary>MEMORY.md memory index</summary>
      <pre id="memory-index"></pre>
    </details>
    <details>
      <summary>memory/ topic files</summary>
      <div id="topics"></div>
    </details>
    <details>
      <summary>notes/wants.md</summary>
      <pre id="wants"></pre>
    </details>
    <details>
      <summary>journal/ recent entries</summary>
      <div id="journal"></div>
    </details>
  </aside>
</main>
<script>
(function () {
  "use strict";
  var byId = function (id) { return document.getElementById(id); };
  var busy = false;

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function messageNode(role, content) {
    var wrap = el("div", "msg " + role);
    wrap.appendChild(el("div", "bubble", content));
    return wrap;
  }

  function renderMessages(messages) {
    var box = byId("messages");
    box.replaceChildren();
    messages.forEach(function (item) {
      box.appendChild(messageNode(item.role, item.content));
    });
    box.scrollTop = box.scrollHeight;
  }

  function appendMessage(role, content) {
    var box = byId("messages");
    box.appendChild(messageNode(role, content));
    box.scrollTop = box.scrollHeight;
  }

  async function refresh() {
    var res = await fetch("/api/state");
    if (!res.ok) throw new Error("Failed to read state");
    var state = await res.json();
    document.title = state.name + " · companion-memory-kit";
    byId("title").textContent = state.name;
    byId("subtitle").textContent =
      "File-based long-memory companion bot · " +
      (state.mock ? "mock mode (no real model calls)" : "connected to a real model");
    byId("mock-badge").classList.toggle("hidden", !state.mock);
    byId("memory-index").textContent = state.memory_index.trim() || "(empty)";
    var topics = byId("topics");
    topics.replaceChildren();
    state.topics.forEach(function (topic) {
      var details = el("details");
      details.appendChild(el("summary", "", topic.path));
      details.appendChild(el("pre", "", topic.content.trim() || "(empty)"));
      topics.appendChild(details);
    });
    byId("wants").textContent = state.wants.trim() || "(empty)";
    var journal = byId("journal");
    journal.replaceChildren();
    state.journal.forEach(function (entry) {
      journal.appendChild(el("h3", "", entry.date));
      journal.appendChild(el("pre", "", entry.content.trim()));
    });
    if (state.consolidate_every > 0) {
      var remaining = Math.max(0, state.consolidate_every - state.turns_since_consolidate);
      byId("memory-status").textContent =
        "Next automatic consolidation in " + remaining + " turns (every " +
        state.consolidate_every + " turns).";
    } else {
      byId("memory-status").textContent =
        'Automatic consolidation is off; click "Consolidate now" to run it manually.';
    }
    return state;
  }

  async function load() {
    try {
      var state = await refresh();
      renderMessages(state.messages);
      byId("status").textContent = state.mock
        ? "Mock mode is on; replies and memory writes are deterministic examples."
        : "Ready.";
    } catch (err) {
      byId("status").textContent = "Failed to load: " + err.message;
    }
  }

  byId("chat-form").addEventListener("submit", async function (event) {
    event.preventDefault();
    if (busy) return;
    var input = byId("input");
    var message = input.value.trim();
    if (!message) return;
    busy = true;
    byId("send").disabled = true;
    input.disabled = true;
    appendMessage("user", message);
    input.value = "";
    byId("status").textContent = "The other side is typing...";
    try {
      var res = await fetch("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: message })
      });
      var data = await res.json();
      if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
      appendMessage("assistant", data.reply);
      var note = "";
      if (data.consolidated) note = "Memory consolidated automatically.";
      else if (data.consolidation_error) note = "Consolidation failed: " + data.consolidation_error;
      byId("status").textContent = note || "Replied.";
      await refresh();
    } catch (err) {
      byId("status").textContent = "Failed to send: " + err.message;
    } finally {
      busy = false;
      byId("send").disabled = false;
      input.disabled = false;
      input.focus();
    }
  });

  byId("consolidate").addEventListener("click", async function () {
    if (busy) return;
    busy = true;
    byId("consolidate").disabled = true;
    byId("status").textContent = "Consolidating memory...";
    try {
      var res = await fetch("/consolidate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}"
      });
      var data = await res.json();
      if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
      var applied = data.applied || {};
      var parts = [];
      if (applied.index_lines_added && applied.index_lines_added.length) {
        parts.push("index +" + applied.index_lines_added.length + " lines");
      }
      if (applied.files_written && applied.files_written.length) {
        parts.push("files " + applied.files_written.join(", "));
      }
      if (applied.journal_file) parts.push("journal " + applied.journal_file);
      byId("status").textContent =
        "Memory consolidated" + (parts.length ? ": " + parts.join("; ") : ".");
      await refresh();
    } catch (err) {
      byId("status").textContent = "Consolidation failed: " + err.message;
    } finally {
      busy = false;
      byId("consolidate").disabled = false;
    }
  });

  load();
})();
</script>
</body>
</html>
"""
