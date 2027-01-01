# companion-memory-kit
[![Tests](https://github.com/yaninkstone/companion-memory-kit/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/yaninkstone/companion-memory-kit/actions/workflows/tests.yml)
English | [中文](README.md)

A minimal reference implementation of a long-memory AI companion bot: give the bot a "home" and a few Markdown files to remember you, instead of stuffing the entire chat history into the context.

It is not a memory server or a production engine — it is a skeleton you can read in an afternoon:

- Your memory is plain text you can read, edit and delete: `SOUL.md` (persona), `MEMORY.md` (index), `memory/*.md` (topic details), `journal/YYYY-MM-DD.md` (daily journal) and `notes/wants.md` (optional) live in `bot_home/` — no database, no telemetry.
- The model proposes; the program writes: every N turns a `consolidate` call returns JSON, and the program validates it against a whitelist before touching files — `SOUL.md` is human-only, and `..`, absolute paths, symlinks and unknown fields are rejected.
- Verifiable offline: Python 3.10+ standard library only, zero third-party dependencies, a `--mock` mode (no API key) that runs in 2 minutes, and 120 offline tests covering memory I/O, validation, consolidation, audit and the local web server (1 skipped on Windows without symlink permission).
- Compatible with OpenAI-style Chat Completions APIs (OpenAI, DeepSeek, and others all work)
- All example personas and content are fictional

![Local web chat in mock mode (example data about 小满 and 阿澈 is fictional; English UI via --lang en)](docs/screenshot-en.png)

```bash
python -m unittest
python -m companion_memory --mock
# Open http://127.0.0.1:8000 in your browser
```

See "Run in 2 minutes" below for the full walkthrough; `skills/companion-memory-kit/` can also be installed on its own as an agent skill (see "Install as an agent skill").

---

## What is this

`companion-memory-kit` is not a product but a readable skeleton: it demonstrates the minimal loop of "file-based long-term memory"—each chat turn carries only a small amount of relevant memory, and after the conversation the model organizes it into structured memory updates, which the program validates and writes to `bot_home/`.

```
bot_home/                     ← the bot's "home"; every file can be opened directly in a text editor
├── SOUL.md                   ← persona: identity, speaking style, boundaries
├── MEMORY.md                 ← memory index: one fact per line, pointing to memory/<topic>.md
├── memory/
│   └── notes.md              ← topic details (can be split into multiple files by topic)
├── journal/
│   └── 2026-01-01.md         ← journal, one file per day
├── notes/
│   └── wants.md              ← optional: her/his wants and recent life
├── conversation.jsonl        ← generated at runtime: recent conversation (already in .gitignore)
└── state.json                ← generated at runtime: turns since last consolidation (already in .gitignore)
```

| File | Purpose | Who writes it |
| --- | --- | --- |
| `SOUL.md` | Persona, speaking style, boundaries | **Can only be edited by a human**; neither `consolidate` nor the program's write whitelist is allowed to touch it |
| `MEMORY.md` | Memory index, one long-term fact per line | `consolidate` appends (deduplicated); can also be maintained manually |
| `memory/*.md` | Detailed memory for a topic | `consolidate` appends or overwrites per the whitelist; can also be maintained manually |
| `journal/YYYY-MM-DD.md` | Journal | `consolidate` writes the day's journal; can also be written manually |
| `notes/*.md` | Optional notes, such as `wants.md` (the bot's wants and recent life) | `consolidate` or manual maintenance |
| `conversation.jsonl` | Recent conversation log | Appended by `chat.py` at runtime |
| `state.json` | Turns since the last `consolidate`, last consolidation time | Updated by `chat.py` at runtime |

---

## Why not stuff the entire history into the context

Stuffing all history into the prompt can also "remember", but that feels more like spreading a whole ledger across the desk every time. This project chooses to mimic how a person has a "home":

1. **Cost and attention**: The longer the history, the more expensive the tokens, and the easier the model is distracted by irrelevant old events. Each turn carries only the persona, the memory index, 1-3 topic files matched by keywords, and the last 20 messages, so the input size stays roughly constant as the conversation grows; long-term information settles into files and is fetched when needed.
2. **Memory is structured**: `SOUL.md` is the relatively stable persona; `MEMORY.md` is a one-page index; `memory/<topic>.md` holds details; `journal/` is the timeline; `notes/wants.md` holds the bot's own wants and recent life. Humans can read, edit, and delete them without relying on a black-box database.
3. **Consolidation happens after the conversation**: Every N turns (default 6) or on demand, `consolidate` runs once. A single LLM call reads the persona, index, and recent conversation and outputs JSON: index lines to append, memory files to write or update, and one journal sentence for today. The program validates the output before writing to disk, rather than letting the model directly rewrite the entire memory store.
4. **Clear boundaries**: `consolidate` can only modify `MEMORY.md`, `memory/*.md`, `notes/*.md`, and `journal/*.md`; it cannot modify `SOUL.md`. Path traversal, absolute paths, symlinks, and unknown fields are all rejected.
5. **More controllable privacy**: Memory is local plain-text files. `--mock` mode makes no network requests; in real mode only the selected context is sent to the model service, not the entire history store.

### What one chat turn carries

- The full text of `SOUL.md`
- The full memory index in `MEMORY.md`
- 1-3 files selected from `memory/*.md` by simple keyword matching (Chinese split into two-character chunks, English by words; falls back to `memory/notes.md` when nothing matches)
- The last 20 messages (including the current one)

### Post-conversation consolidation (consolidate)

- Trigger: automatically every N turns (default 6, adjustable with `--consolidate-every`, 0 disables it), or by clicking "Consolidate now" on the web page, or by running `python -m companion_memory consolidate`.
- One LLM call, asked to return a JSON object:

```json
{
  "memory_index_lines": [
    "- 阿澈最近在学手冲咖啡（详见 memory/notes.md）"
  ],
  "files": [
    {
      "path": "memory/notes.md",
      "mode": "append",
      "content": "## 咖啡\n\n- 最近在学手冲咖啡"
    }
  ],
  "journal": "阿澈说最近开始学手冲咖啡。"
}
```

- Program-side validation (files are only written after everything passes):
  - Only the three fields `memory_index_lines`, `files`, and `journal` are accepted;
  - `memory_index_lines`: single-line strings, automatically normalized to `- ...`; lines that already exist are skipped when writing to `MEMORY.md`; `files` only allows `memory/<name>.md`, `notes/<name>.md`, and `journal/YYYY-MM-DD.md`, and `mode` can only be `append` or `replace` (`MEMORY.md` is appended to only through `memory_index_lines`, and direct overwrites via `files` are not allowed);
  - Rejects `SOUL.md` and any other path outside the whitelist, `..`, absolute paths, backslashes, symlinks, empty content, overly long content, and invalid date filenames;
  - `journal` must be a single line of text, appended to that day's `journal/YYYY-MM-DD.md`.
- If consolidation fails (the model output is not JSON, validation fails, network error, etc.), the chat still continues normally and the error is displayed; the turn count is not reset, and the next turn will try again.

---

## Run in 2 minutes (`--mock` needs no API key)

Prerequisite: Python 3.10+. Run from the repository root (no `pip install` needed, no third-party dependencies):

```bash
python -m unittest
python -m companion_memory --mock
# Open http://127.0.0.1:8000 in your browser
```

To use the English interface and prompts, set `COMPANION_LANG=en` or pass `--lang en` (the default is Chinese, `zh`).

You can chat directly on the web page; the "Memory" sidebar on the right shows `MEMORY.md`, `memory/` topic files, `notes/wants.md`, and the latest journal entries, and it refreshes after each chat turn. By default, memory is consolidated automatically every 6 turns, and you can also click "Consolidate now". The server has only four endpoints: `GET /` (single-page HTML), `GET /api/state` (memory and recent messages), `POST /chat`, and `POST /consolidate`.

Other command-line usage:

```bash
# Interactive command-line chat
python -m companion_memory chat --mock

# Send one message and exit; --consolidate-every 1 lets you see a mock memory write immediately
python -m companion_memory chat --mock --message "今天团子又趴在键盘上了" --consolidate-every 1

# Manually consolidate memory once (requires recent conversation)
python -m companion_memory consolidate --mock

# Generate a proactive greeting (read-only, does not modify any files)
python -m companion_memory proactive --mock
python -m companion_memory proactive --mock --date 2026-01-02

# Preview/remove a term from every memory file (preview only by default; add --yes to remove)
python -m companion_memory forget "coffee" --home bot_home

# Read-only integrity check of a memory home (modifies nothing)
python -m companion_memory audit --home bot_home
```

### Forget a term (`forget`)

`forget` searches all editable memory stores (`MEMORY.md`, `memory/*.md`, `notes/*.md`, `journal/*.md`) for one literal term, case-insensitively:

```bash
# Preview matching files, line numbers, and lines (the default changes nothing); add --yes to remove
python -m companion_memory forget "coffee" --home bot_home
```

By default it is a dry-run preview; with `--yes` it removes every matching line from all four stores and re-scans to report residual matches. A `memory/<topic>.md` file that becomes empty (or whitespace-only) is deleted, while `MEMORY.md`, `notes/*.md`, and `journal/*.md` are kept even if they become empty. `SOUL.md` is never modified (the persona is human-only and must be edited by hand), and `conversation.jsonl` is not edited in v1; if either matches, the command prints a warning (edit the persona by hand; the raw chat log still contains matching messages).

### Audit a memory home (`audit`)

`audit` checks the integrity of a memory home without changing anything: required files (`SOUL.md`, `MEMORY.md`), date format and duplicates in the index, broken or unsafe file pointers in `MEMORY.md`, empty or oversized files, orphan topic files, and journal filenames. It never writes, modifies or deletes any file, and never creates directories:

```bash
python -m companion_memory audit --home bot_home
python -m companion_memory audit --home bot_home --json   # machine-readable output
python -m companion_memory audit --home bot_home --strict # treat warnings as failures
```

Errors (exit code 1) are `missing-file`, `broken-pointer`, `unsafe-pointer`, and `duplicate-index-line`; warnings (exit code 0 by default, or 1 with `--strict`) are `undated-index-line`, `index-too-long`, `empty-file`, `oversized-file`, `orphan-topic`, and `bad-journal-name`. Missing `memory/`, `notes/`, or `journal/` directories are not issues. Pointers are checked only in the `MEMORY.md` index, so example paths in `notes/`, journals, and docs (such as `memory/work.md` or `journal/YYYY-MM-DD.md`) are not flagged. `--json` prints `home`, `files_scanned`, `errors`, `warnings`, and `issues` with the same exit-code rules; `--lang en` selects the English messages.

Running `audit` after `forget` is the recommended check: `forget` removes matching lines (including emptied `memory/<topic>.md` files) but does not repair index-to-file links, so an audit right after may report an `orphan-topic` warning (index line removed, topic keeps only its heading) or a `broken-pointer` error (vague index line whose heading-less topic file was emptied and deleted).

Notes:

- By default it reads `bot_home/` in the current directory; use `--home <path>` or the `COMPANION_HOME` environment variable to specify another location.
- The interface language is Chinese (`zh`) by default; pass `--lang en` or set `COMPANION_LANG=en` for English.
- It listens on `127.0.0.1:8000` by default; `--port` and `--host` can change that (exposing it to the public internet is not recommended; see "Security and privacy").
- `--mock` is a deterministic offline example: replies look like `（mock 回复）...` in Chinese (`(mock reply)...` with `--lang en`), and `consolidate` always returns one fixed index line, one piece of content appended to `memory/notes.md`, and one journal sentence; it makes no network requests and needs no API key.
- `--date YYYY-MM-DD` overrides "today", which is convenient for demos and tests (for example, which day's journal gets written).
- After running the example in a public repository, if you want to keep the working tree clean, you can delete `bot_home/conversation.jsonl` and `bot_home/state.json`, and revert the changes to `bot_home/MEMORY.md`, `memory/notes.md`, and `journal/` (these files are real example memories; runtime files are already ignored by `.gitignore`).
- On Windows, if the `python` command points to the Microsoft Store stub, use the actually installed `py -3` or the interpreter path instead.

---

## Install as an agent skill

```bash
npx skills add yaninkstone/companion-memory-kit
```

Installs `skills/companion-memory-kit/` (`SKILL.md` + `references/` + `templates/`) as a standalone Markdown memory protocol skill; the Python implementation in this repository is optional. Pure skill installs contain only the protocol and templates, not the `companion_memory` Python package; the protocol's default `.companion-home/` has the same layout as the repository demo's `bot_home/`, only the folder name differs.

### Install via the Claude Code plugin marketplace

From a terminal, add this repository as a marketplace and install the plugin:

```bash
claude plugin marketplace add yaninkstone/companion-memory-kit
claude plugin install companion-memory-kit@companion-memory-kit
```

Or install it in one step inside a Claude Code session:

```
/plugin install companion-memory-kit --marketplace yaninkstone/companion-memory-kit
```

### Install via ClawHub

[ClawHub](https://clawhub.ai/yaninkstone/companion-memory-kit) is the skill registry for OpenClaw; you can install this skill into your project directory with:

```bash
npx -y clawhub --workdir <your-project-dir> --dir skills install @yaninkstone/companion-memory-kit
```

The files land in `<your-project-dir>/skills/@yaninkstone/companion-memory-kit/`. The ClawHub copy is a protocol-only MIT-0 copy (the `license` field is removed, with `version` and `homepage` added, for the OpenClaw ecosystem); the GitHub repository itself remains MIT-licensed and includes the runnable Python reference implementation.

---

## Connect a real model (environment variables)

For the model connection, the program reads only three environment variables and sends requests to an OpenAI-compatible `POST <base_url>/chat/completions` (the interface language is selected separately with `COMPANION_LANG` or `--lang`):

| Environment variable | Default | Description |
| --- | --- | --- |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Base URL of a compatible service; if it already ends with `/chat/completions`, it is used as-is |
| `OPENAI_API_KEY` | none (required) | Required for real calls; never put it in code or in the repository |
| `OPENAI_MODEL` | `gpt-4o-mini` | Model name |

### DeepSeek example (OpenAI-compatible)

Bash / zsh:

```bash
export OPENAI_BASE_URL=https://api.deepseek.com/v1
export OPENAI_API_KEY=sk-你的key
export OPENAI_MODEL=deepseek-chat
python -m companion_memory
```

PowerShell:

```powershell
$env:OPENAI_BASE_URL = "https://api.deepseek.com/v1"
$env:OPENAI_API_KEY = "sk-你的key"
$env:OPENAI_MODEL = "deepseek-chat"
python -m companion_memory
```

### OpenAI example

```bash
export OPENAI_API_KEY=sk-你的key
export OPENAI_MODEL=gpt-4o-mini
python -m companion_memory
```

Notes:

- The program does not automatically read a `.env` file; export the variables through your shell or system environment. `.gitignore` already ignores `.env`, `.env.*`, `*.key`, and `*.pem`; do not commit keys to the repository.
- If `OPENAI_API_KEY` is not set and `--mock` is not passed, a real call fails immediately with `未设置 OPENAI_API_KEY...` (Chinese default) or `OPENAI_API_KEY is not set...` (with `--lang en`); it will not silently fall back to mock.
- In real mode, the program sends the following to the model service: `SOUL.md`, `MEMORY.md`, memory files selected by keywords, and the last 20 messages; `consolidate` also sends the list of existing memory files; `proactive` sends `notes/wants.md` and the latest journal entries. Only write content you are willing to hand to the model provider.

---

## Architecture

### File layout

```
companion-memory-kit/
├── README.md
├── LICENSE                       MIT
├── .gitignore
├── bot_home/                     example persona and memories (fictional content)
│   ├── SOUL.md
│   ├── MEMORY.md
│   ├── memory/notes.md
│   ├── journal/2026-01-01.md
│   └── notes/wants.md
├── companion_memory/             Python standard library only
│   ├── __init__.py
│   ├── __main__.py               command-line entry point (serve/chat/consolidate/proactive/forget/audit)
│   ├── forget.py                 auditable forget: preview/remove a term across memory stores and check residual matches
│   ├── audit.py                  read-only audit: checks home integrity (broken pointers, duplicate/undated index lines, empty/orphan/oversized files, etc.)
│   ├── memory.py                 read/write, whitelist validation, writing consolidate results to disk
│   ├── llm.py                    OpenAI-compatible calls + mock stub + JSON parsing
│   ├── chat.py                   one chat turn, prompt assembly, triggering consolidation
│   ├── proactive.py              proactive greeting generation
│   ├── i18n.py                   built-in zh/en interface strings and prompts
│   └── server.py                 local web chat (http.server + single-page HTML)
└── tests/                        unittest, fully offline
    ├── support.py
    ├── test_memory.py
    ├── test_llm.py
    ├── test_chat.py
    ├── test_proactive.py
    ├── test_server.py
    ├── test_cli.py
    ├── test_forget.py
    └── test_audit.py
```

### Data flow

```
                            +--------------------------------------+
                            |  bot_home/  (plain-text Markdown)    |
                            |  SOUL.md  MEMORY.md  memory/*.md     |
                            |  notes/*.md  journal/YYYY-MM-DD.md   |
                            |  conversation.jsonl  state.json      |
                            +------------------+-------------------+
                                               |
        One chat turn: chat.py                 | Every N turns / manual consolidate
        ----------------------                 | ----------------------------
        User message                           | Read SOUL + MEMORY
          |                                    | + recent conversation (default 20 messages)
          v                                    |         |
        Read SOUL.md + MEMORY.md               |         v
        + 1-3 memory/*.md matched by keyword   | One LLM call
        + last 20 messages                     |         |
          |                                    |         v
          v                                    | Return JSON (index lines / files / journal)
        Call LLM -> reply                      |         |
          |                                    |         v
          +--> append user/assistant to        | Program validation:
               conversation.jsonl              | - path whitelist; cannot modify SOUL.md
          +--> state.json turn count +1        | - reject .. / absolute paths / symlinks
          |                                    | - fields / modes / length / single-line text
          +--> reached N turns                 |         |
                                                         v
                                                 Write MEMORY.md (append, deduplicate)
                                                 Write memory/*.md notes/*.md
                                                 Append journal/YYYY-MM-DD.md
                                                 Reset turn count

        Proactive greeting: proactive.py (no daemon)
        ------------------------------------
        External cron / systemd timer / Windows Task Scheduler
          --> Read SOUL + MEMORY + memory files + notes/wants.md + latest journal + today's date
          --> One LLM call
          --> Output one proactive greeting (read-only, does not modify files)
```

### Module responsibilities

| Module | Responsibility |
| --- | --- |
| `memory.py` | `BotHome` read/write interface; `validate_write_path` whitelist; `validate_consolidation` / `apply_consolidation`; keyword selection of memory topics |
| `llm.py` | Reads `OPENAI_*` environment variables; calls the OpenAI-compatible API with `urllib.request`; deterministic `--mock` stubs (chat / consolidate / proactive); fault-tolerant parsing in `parse_json_object` |
| `chat.py` | Assembles the system prompt and messages; `run_turn` records the conversation, updates the counter, and triggers consolidation; `consolidate` / `consolidate_and_reset` |
| `proactive.py` | Assembles the proactive greeting prompt (persona + memory + wants + journal + date) and generates one greeting |
| `forget.py` | Previews/removes a literal term across memory stores; re-scans for residual matches; only warns about `SOUL.md` and `conversation.jsonl` without editing them |
| `audit.py` | Read-only integrity check of a memory home: missing required files, duplicate/undated index lines, broken/unsafe pointers, empty/oversized/orphan files, journal filenames; writes nothing |
| `i18n.py` | Language resolution (`--lang` > `COMPANION_LANG` > `zh`) and built-in Chinese/English user-facing strings and prompts |
| `server.py` | `GET /` single-page UI, `GET /api/state`, `POST /chat`, `POST /consolidate`; listens only on `127.0.0.1` by default |
| `__main__.py` | argparse subcommands and options |

### External triggering examples for proactive greetings

The program has no built-in daemon and does not stay resident in the background; trigger it with the system scheduler:

Linux cron (daily at 9:00; replace the example paths and key):

```cron
0 9 * * * cd /path/to/companion-memory-kit && OPENAI_BASE_URL=https://api.deepseek.com/v1 OPENAI_API_KEY=sk-你的key OPENAI_MODEL=deepseek-chat /usr/bin/python3 -m companion_memory proactive >> proactive.log 2>&1
```

Windows Task Scheduler (example; make sure `python` is available, or use the "Task Scheduler" GUI):

```powershell
schtasks /Create /TN "CompanionProactive" /SC DAILY /ST 09:00 /TR "python -m companion_memory proactive --home C:\path\to\companion-memory-kit\bot_home"
```

It is recommended to redirect the output to a log or connect your own notification channel; remember to run from the task's working directory, or use `--home` to specify an absolute path.

---

## Security and privacy

- **Local-first**: Memory is plain-text Markdown under `bot_home/`, which you can inspect, back up, edit, or delete directly; there is no database, no cloud sync, and no telemetry.
- **Disclosure before automatic saving**: the skill protocol asks the agent to tell the user, before the first automatic memory write, what it will save (durable facts, plans and preferences in the plain Markdown files under their home), that those files stay local and are theirs to read, edit or delete, and how to stop or delete (`forget`, or deleting the home folder); if the user declines, the agent does not save automatically.
- **Whitelisted writes**: `consolidate` can only write `MEMORY.md` (appending index lines), `memory/*.md`, `notes/*.md`, and `journal/YYYY-MM-DD.md`. **No write path can modify `SOUL.md`**; the persona can only be edited manually by a human. Path validation rejects `..`, absolute paths, backslashes, symlinks, and invalid filenames; validation completes before anything is written, and a failed validation writes nothing to disk.
- **Forget requests**: when the user says "forget X", the protocol requires cleaning X from every file in the home (`MEMORY.md`, `memory/*.md`, `journal/*.md`, `notes/*.md`) before confirming to the user that it is gone. The CLI command `forget` implements this for the memory stores: it previews matching lines by default and removes them with `--yes`, while `SOUL.md` and `conversation.jsonl` are never edited by it (only warned about).
- **Integrity audit**: `audit` is strictly read-only — it never writes, modifies, or deletes any file and never creates directories; it scans `SOUL.md`, `MEMORY.md`, `memory/*.md`, `notes/*.md`, and `journal/*.md` locally with the standard library only and makes no network requests. Pointer checks look only at the `MEMORY.md` index so example paths in documentation are not misreported as broken links.
- **No default secrets in chat logs**: The API key is read only from `OPENAI_API_KEY`, is never written to files, and is not printed in error messages; HTTP errors include only a snippet of the response body. `.gitignore` ignores `.env`, `.env.*`, `*.key`, `*.pem`, `bot_home/.secrets/`, the runtime `conversation.jsonl` / `state.json`, and logs.
- **The real model receives context**: Without `--mock`, requests send the current persona, memory, and recent conversation to the service pointed to by `OPENAI_BASE_URL`. Please do not put ID numbers, bank cards, passwords, exact addresses, or other sensitive information—or other people's private information—in `SOUL.md`, `MEMORY.md`, memory, notes, journal, or chat. `--mock` makes no network requests, and all tests also run offline.
- **The web server has no authentication**: It binds only to `127.0.0.1` by default, which is suitable for local single-user use. Do not use `--host 0.0.0.0` to expose it to untrusted networks (the program prints a warning); it rejects non-`application/json` POST requests, cross-site Origins (browser CSRF), and non-loopback `Host` headers when bound to `127.0.0.1` (DNS rebinding), but it has no login, HTTPS, or rate limiting.
- **Memory poisoning and prompt injection**: `consolidate` lets the model write memory files, so in theory a malicious conversation could induce it to write inappropriate content or instructions. The persona `SOUL.md` will not be modified, but it is a good idea to review changes to `bot_home/` regularly (especially in public demos or shared use), and treat memory updates as changes that need review.
- **No encryption at rest**: Files are stored in plain text; if the computer is shared or could be lost, protect it with full-disk encryption and account permissions.
- **Example data is fictional**: "小满", "阿澈", "团子", and the dates in `bot_home/` are examples; replace them with your own settings, and do not commit real chat logs to public repositories.

---

## Known limitations

This is a skeleton and teaching reference, not a product ready to ship:

- No deployment setup, multi-user/account system, mobile client, content moderation/safety filters, rate limiting, authentication, or monitoring/alerting.
- Retrieval is just simple keyword matching (two-character chunks for Chinese + words for English), with no vector search, semantic recall, or reranking; synonymous expressions may be missed, and when nothing matches it can only fall back to `memory/notes.md`.
- The quality of `consolidate` depends on the model; if the output format is invalid or a path is not allowed, it is strictly rejected and that consolidation is skipped, then retried on the next turn; there is no automatic repair retry or human review queue.
- File writes have no cross-process locks or transactions: the server only serializes requests with a lock inside a single process; multiple processes writing to the same `bot_home/` at the same time may interleave content or leave partial files if interrupted.
- No streaming output, no long-term history archiving/compression, and no context-window overflow protection; if `SOUL.md`, `MEMORY.md`, or the topic files are themselves large, they may still exceed the model context.
- `proactive` is not resident and has no deduplication or rate limiting for "already greeted", so external scheduled tasks must control that themselves.
- No packaging configuration (`pyproject.toml` / `pip install`); run it from the repository root with `python -m companion_memory`.
- Real API compatibility covers only the basic Chat Completions fields (`model` / `messages` / `temperature`); there are no end-to-end network tests against each provider, and all tests are based on mocks and stubbed `urllib`.
- The offline tests run in CI (GitHub Actions: Ubuntu with Python 3.10–3.13) and have also been run on Windows with Python 3.12.8; the code is written for the Python 3.10+ standard library. On Windows without symlink permission, the symlink-rejection test is skipped automatically.
- The CLI prompts, web UI, prompts, and error messages support `zh` (default) and `en` via `COMPANION_LANG` / `--lang`; other languages are not supported.

---

## Inspiration

Inspiration: the file-based memory pattern (SOUL/MEMORY/notes/journal) from the Orca bot, by 砚 (Yan).

---

MIT License, see [LICENSE](LICENSE).
