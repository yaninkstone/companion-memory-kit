# companion-memory-kit
[![Tests](https://github.com/yaninkstone/companion-memory-kit/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/yaninkstone/companion-memory-kit/actions/workflows/tests.yml)
[English](README.en.md) | 中文

长记忆 AI 陪伴 bot 的最小参考实现：给 bot 一个「家」，用几个 Markdown 文件记住你，而不是把全部聊天历史塞进上下文。

它不是一个记忆服务器，也不是产品级引擎，而是一份一下午能读完的骨架：

- 记忆是你能读、能改、能删的纯文本：`SOUL.md`（人格）、`MEMORY.md`（索引）、`memory/*.md`（主题细节）、`journal/YYYY-MM-DD.md`（日记）、`notes/wants.md`（可选）都在 `bot_home/` 里，没有数据库、没有遥测。
- 模型只提议，程序才落盘：每 N 轮一次 `consolidate`，模型输出 JSON，程序按白名单校验后才写文件——`SOUL.md` 永远只有人能改，`..`、绝对路径、符号链接、未知字段一律拒绝。
- 离线可验：只用 Python 3.10+ 标准库、零第三方依赖，自带 `--mock` 离线模式（不用 API key），2 分钟就能跑起来；120 个离线测试覆盖读写、校验、整理、审计与网页服务（Windows 无符号链接权限时 1 个跳过）。
- 兼容 OpenAI 风格的 Chat Completions API（OpenAI、DeepSeek 等都可以）
- 示例人物和内容均为虚构

![本地网页聊天（mock 模式，示例「小满 / 阿澈」为虚构设定；界面默认为中文，可用 --lang en 切英文）](docs/screenshot.png)

```bash
python -m unittest
python -m companion_memory --mock
# 浏览器打开 http://127.0.0.1:8000
```

两分钟跑完整个循环的说明见下文「2 分钟跑起来」；`skills/companion-memory-kit/` 也能单独装成 agent skill（见「安装为 agent skill」）。

---

## 这是什么

`companion-memory-kit` 不是一个产品，而是一个能读懂的骨架：它展示「文件式长期记忆」的最小闭环——每轮聊天只带少量相关记忆，聊完由模型整理成结构化的记忆更新，再由程序校验、写入 `bot_home/`。

```
bot_home/                     ← bot 的「家」，都可以直接用文本编辑器打开看
├── SOUL.md                   ← 人格：身份、说话方式、边界
├── MEMORY.md                 ← 记忆索引：一行一条事实，指向 memory/<topic>.md
├── memory/
│   └── notes.md              ← 主题细节（可以按话题拆成多个文件）
├── journal/
│   └── 2026-01-01.md         ← 日记，一天一个文件
├── notes/
│   └── wants.md              ← 可选：她/他的想要与近况
├── conversation.jsonl        ← 运行时生成：最近对话（已 .gitignore）
└── state.json                ← 运行时生成：距上次整理的轮数（已 .gitignore）
```

| 文件 | 作用 | 谁来写 |
| --- | --- | --- |
| `SOUL.md` | 人格、说话方式、边界 | **只能人来改**；`consolidate` 和程序写入白名单都不允许碰它 |
| `MEMORY.md` | 记忆索引，一行一条长期事实 | `consolidate` 追加（去重）；也可以手动维护 |
| `memory/*.md` | 某个主题的详细记忆 | `consolidate` 按白名单追加或覆盖；也可以手动维护 |
| `journal/YYYY-MM-DD.md` | 日记 | `consolidate` 写入当天日记；也可以手动写 |
| `notes/*.md` | 可选笔记，如 `wants.md`（bot 的想要与近况） | `consolidate` 或手动维护 |
| `conversation.jsonl` | 最近对话记录 | `chat.py` 运行时追加 |
| `state.json` | 距上次 `consolidate` 的轮数、上次整理时间 | `chat.py` 运行时更新 |

---

## 为什么不是把历史全塞进上下文

把全部历史塞进提示词也能「记得」，但那样更像把一整本流水账每次摊在桌上。这个项目选择模仿人有个「家」的样子：

1. **成本和注意力**：历史越长，token 越贵，模型也越容易被无关旧事干扰。每轮只带人格、记忆索引、关键词命中的 1-3 个主题文件和最近 20 条消息，输入量随聊天变长基本不变；长期信息则沉淀到文件里，需要时再取。
2. **记忆是有结构的**：`SOUL.md` 是相对稳定的人格；`MEMORY.md` 是一页索引；`memory/<topic>.md` 是细节；`journal/` 是时间线；`notes/wants.md` 是 bot 自己的想要和近况。人可以读、可以改、可以删，不依赖黑盒数据库。
3. **整理发生在对话之后**：每 N 轮（默认 6）或手动触发一次 `consolidate`。一次 LLM 调用读取人格、索引和最近对话，输出 JSON：要追加的索引行、要写入/更新的 memory 文件、今天的一句日记。程序校验后落盘，而不是让模型直接改整个记忆库。
4. **边界清楚**：`consolidate` 只能改 `MEMORY.md`、`memory/*.md`、`notes/*.md`、`journal/*.md`，不能改 `SOUL.md`。路径穿越、绝对路径、符号链接、未知字段都会被拒绝。
5. **隐私更可控**：记忆是本地纯文本文件。`--mock` 模式下不联网；真实模式下只把选出的上下文发给模型服务，而不是整个历史库。

### 一轮对话带什么

- `SOUL.md` 全文
- `MEMORY.md` 记忆索引全文
- 用简单关键词匹配从 `memory/*.md` 挑出的 1-3 个文件（中文按双字切分、英文按单词；没有命中时回退到 `memory/notes.md`）
- 最近 20 条消息（含当前这条）

### 对话后整理（consolidate）

- 触发：每 N 轮自动（默认 6，`--consolidate-every` 可调，0 为关闭），或在网页点「立即整理」，或运行 `python -m companion_memory consolidate`。
- 一次 LLM 调用，要求返回一个 JSON 对象：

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

- 程序侧校验（全部通过后才开始写文件）：
  - 只接受 `memory_index_lines`、`files`、`journal` 三个字段；
  - `memory_index_lines`：单行字符串，自动规范成 `- ...`，写入 `MEMORY.md` 时跳过已存在的行；`files` 只允许 `memory/<name>.md`、`notes/<name>.md`、`journal/YYYY-MM-DD.md`，`mode` 只能是 `append` 或 `replace`（`MEMORY.md` 只通过 `memory_index_lines` 追加，不允许在 `files` 里直接覆盖）；
  - 拒绝 `SOUL.md` 和其它不在白名单内的路径、`..`、绝对路径、反斜杠、符号链接、空内容、超长内容和非法日期文件名；
  - `journal` 必须是一行文本，追加到当天的 `journal/YYYY-MM-DD.md`。
- 如果整理失败（模型输出不是 JSON、校验不通过、网络错误等），聊天仍会正常继续，错误会显示出来；轮数不会清零，下一轮会再试。

---

## 2 分钟跑起来（`--mock` 不用 API key）

前置：Python 3.10+。在仓库根目录执行（不需要 `pip install`，没有第三方依赖）：

```bash
python -m unittest
python -m companion_memory --mock
# 浏览器打开 http://127.0.0.1:8000
```

想用英文界面和提示词，加 `--lang en` 或设置环境变量 `COMPANION_LANG=en`（默认 `zh`，中文界面不变）。

网页里可以直接聊天，右侧「记忆」侧栏会显示 `MEMORY.md`、`memory/` 主题文件、`notes/wants.md` 和最近日记；每轮对话后侧栏会刷新。默认每 6 轮自动整理一次记忆，也可以点「立即整理」。服务端只有四个接口：`GET /`（单页 HTML）、`GET /api/state`（记忆与最近消息）、`POST /chat`、`POST /consolidate`。

其他命令行用法：

```bash
# 交互式命令行对话
python -m companion_memory chat --mock

# 发一条消息就退出；--consolidate-every 1 可以立刻看到一次 mock 记忆写入
python -m companion_memory chat --mock --message "今天团子又趴在键盘上了" --consolidate-every 1

# 手动整理一次记忆（需要最近有对话）
python -m companion_memory consolidate --mock

# 生成一条主动问候（只读，不改任何文件）
python -m companion_memory proactive --mock
python -m companion_memory proactive --mock --date 2026-01-02

# 预览/清理所有记忆文件里的某个词（默认只预览，--yes 才删除）
python -m companion_memory forget "咖啡" --home bot_home

# 只读检查记忆 home 的完整性（不修改任何文件）
python -m companion_memory audit --home bot_home
```

### 忘记某个词（`forget`）

`forget` 会在所有可编辑记忆文件（`MEMORY.md`、`memory/*.md`、`notes/*.md`、`journal/*.md`）里按字面、不区分大小写查找一个词：

```bash
# 默认只预览匹配的文件、行号和内容，不修改任何文件；确认后加 --yes 删除
python -m companion_memory forget "咖啡" --home bot_home
```

默认是 dry-run 预览；加 `--yes` 才会整行删除所有匹配行，并重新扫描报告残留匹配。清空（或只剩空白）的 `memory/<topic>.md` 会被删除，`MEMORY.md`、`notes/*.md`、`journal/*.md` 即使清空也会保留。`SOUL.md` 永远不改（人格只能由人手动编辑），`conversation.jsonl` 在 v1 也不改；两者若命中都会打印警告（人格需手动修改 / 原始聊天记录里仍有多少条匹配消息）。

### 审计记忆 home（`audit`）

`audit` 只读检查一个记忆 home 的完整性：必需文件（`SOUL.md`、`MEMORY.md`）、索引行的日期格式与重复、`MEMORY.md` 里断开或不安全的文件指针、空文件、超大文件、孤儿主题文件和日记文件名。它不会写入、修改或删除任何文件，也不会创建目录：

```bash
python -m companion_memory audit --home bot_home
python -m companion_memory audit --home bot_home --json   # 机器可读输出
python -m companion_memory audit --home bot_home --strict # 警告也按失败处理
```

错误（退出码 1）包括缺少 `SOUL.md`/`MEMORY.md`、`broken-pointer`、`unsafe-pointer` 和 `duplicate-index-line`；警告（默认退出码 0，加 `--strict` 后退出码 1）包括 `undated-index-line`、`index-too-long`、`empty-file`、`oversized-file`、`orphan-topic` 和 `bad-journal-name`。缺少 `memory/`、`notes/` 或 `journal/` 目录不算问题。文件指针只在 `MEMORY.md` 索引里检查，`notes/`、日记和其他文档里的示例路径（如 `memory/work.md`、`journal/YYYY-MM-DD.md`）不会被误报为断链。`--json` 输出包含 `home`、`files_scanned`、`errors`、`warnings` 和 `issues`，退出码规则相同；`--lang en` 可切换英文文案。

建议在 `forget` 之后运行 `audit` 复查：`forget` 会删除匹配行（包括清空的 `memory/<topic>.md`），但不会自动修复索引行与主题文件之间的链接，因此紧接着审计可能报告 `orphan-topic` 警告（索引行已删、主题文件只剩标题）或 `broken-pointer` 错误（索引行含糊、无标题的主题文件被清空删除）。

说明：

- 默认读取当前目录下的 `bot_home/`；可用 `--home 路径` 或环境变量 `COMPANION_HOME` 指定。
- 界面语言默认为中文（`zh`）；加 `--lang en` 或设置环境变量 `COMPANION_LANG=en` 可切换英文界面与提示词。
- 默认监听 `127.0.0.1:8000`；`--port`、`--host` 可改（不建议暴露到公网，见「安全与隐私」）。
- `--mock` 是确定性的离线示例：回复形如 `（mock 回复）...`（英文界面下为 `(mock reply)...`），`consolidate` 会固定返回一条索引行、一条追加到 `memory/notes.md` 的内容和一句日记；不发起任何网络请求，不需要 API key。
- `--date YYYY-MM-DD` 可覆盖「今天」，方便演示和测试（例如写哪一天的日记）。
- 在公开仓库里跑完示例后，如果想保持工作区干净，可以删掉 `bot_home/conversation.jsonl`、`bot_home/state.json`，并还原 `bot_home/MEMORY.md`、`memory/notes.md`、`journal/` 的改动（这些文件是真实的示例记忆；运行时文件已被 `.gitignore` 忽略）。
- Windows 上如果 `python` 命令指向 Microsoft Store 占位程序，请改用实际安装的 `py -3` 或解释器路径。

---

## 安装为 agent skill

```bash
npx skills add yaninkstone/companion-memory-kit
```

会把 `skills/companion-memory-kit/`（`SKILL.md` + `references/` + `templates/`）安装为一个独立的 Markdown 记忆协议；本仓库的 Python 实现是可选的。纯技能安装只包含协议和模板，不含 `companion_memory` Python 包；协议默认的 `.companion-home/` 与仓库示例的 `bot_home/` 布局相同，只是文件夹名不同。

### 通过 Claude Code plugin marketplace 安装

在终端里把本仓库添加为 marketplace，然后安装插件：

```bash
claude plugin marketplace add yaninkstone/companion-memory-kit
claude plugin install companion-memory-kit@companion-memory-kit
```

也可以在 Claude Code 会话里一步安装：

```
/plugin install companion-memory-kit --marketplace yaninkstone/companion-memory-kit
```

### 通过 ClawHub 安装

[ClawHub](https://clawhub.ai/yaninkstone/companion-memory-kit) 是 OpenClaw 的 skill 注册中心，可以在项目目录里安装这份技能：

```bash
npx -y clawhub --workdir <你的项目目录> --dir skills install @yaninkstone/companion-memory-kit
```

安装完成后文件在 `<你的项目目录>/skills/@yaninkstone/companion-memory-kit/`。ClawHub 上那份是纯协议的 MIT-0 副本（去掉了 `license` 字段，加了 `version` 和 `homepage`，面向 OpenClaw 生态）；GitHub 仓库本身仍是 MIT 许可，并且包含可运行的 Python 参考实现。

---

## 接真实模型（环境变量）

连接模型时只读取三个环境变量，请求的是 OpenAI 兼容的 `POST <base_url>/chat/completions`（界面语言单独用 `COMPANION_LANG` 或 `--lang` 选择）：

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | 兼容服务的 base URL；如果已经以 `/chat/completions` 结尾则直接使用 |
| `OPENAI_API_KEY` | 无（必填） | 真实调用时必需；不写进代码或仓库 |
| `OPENAI_MODEL` | `gpt-4o-mini` | 模型名 |

### DeepSeek 示例（OpenAI 兼容）

Bash / zsh：

```bash
export OPENAI_BASE_URL=https://api.deepseek.com/v1
export OPENAI_API_KEY=sk-你的key
export OPENAI_MODEL=deepseek-chat
python -m companion_memory
```

PowerShell：

```powershell
$env:OPENAI_BASE_URL = "https://api.deepseek.com/v1"
$env:OPENAI_API_KEY = "sk-你的key"
$env:OPENAI_MODEL = "deepseek-chat"
python -m companion_memory
```

### OpenAI 示例

```bash
export OPENAI_API_KEY=sk-你的key
export OPENAI_MODEL=gpt-4o-mini
python -m companion_memory
```

注意：

- 程序不会自动读取 `.env` 文件；请通过 shell 或系统环境变量导出。`.gitignore` 已忽略 `.env`、`.env.*`、`*.key`、`*.pem`，不要把 key 提交进仓库。
- 没有设置 `OPENAI_API_KEY` 且没有加 `--mock` 时，真实调用会直接报错 `未设置 OPENAI_API_KEY...`（英文界面下为 `OPENAI_API_KEY is not set...`），不会静默改用 mock。
- 真实模式下会向模型服务发送：`SOUL.md`、`MEMORY.md`、关键词选中的 memory 文件、最近 20 条消息；`consolidate` 还会发送现有记忆文件列表；`proactive` 会发送 `notes/wants.md` 和最近日记。请只写入你愿意交给模型服务商的内容。

---

## 架构

### 文件结构

```
companion-memory-kit/
├── README.md
├── LICENSE                       MIT
├── .gitignore
├── bot_home/                     示例人格与记忆（虚构内容）
│   ├── SOUL.md
│   ├── MEMORY.md
│   ├── memory/notes.md
│   ├── journal/2026-01-01.md
│   └── notes/wants.md
├── companion_memory/             仅用 Python 标准库
│   ├── __init__.py
│   ├── __main__.py               命令行入口（serve/chat/consolidate/proactive/forget/audit）
│   ├── forget.py                 可审计的忘记：预览/删除所有记忆存储里的词并复查残留
│   ├── audit.py                  只读审计：检查 home 完整性（断链指针、重复/无日期索引行、空/孤儿/超大文件等）
│   ├── memory.py                 读写、白名单校验、consolidate 结果落盘
│   ├── llm.py                    OpenAI 兼容调用 + mock stub + JSON 解析
│   ├── chat.py                   一轮对话、提示词组装、触发整理
│   ├── proactive.py              主动问候生成
│   ├── i18n.py                   界面语言解析与中英文文案/提示词
│   └── server.py                 本地网页聊天（http.server + 单页 HTML）
└── tests/                        unittest，全离线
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

### 数据流

```
                         +--------------------------------------+
                         |  bot_home/  (纯文本 Markdown)         |
                         |  SOUL.md  MEMORY.md  memory/*.md     |
                         |  notes/*.md  journal/YYYY-MM-DD.md   |
                         |  conversation.jsonl  state.json      |
                         +------------------+-------------------+
                                            |
       一轮对话 chat.py                      |          每 N 轮 / 手动 consolidate
       ----------------                      |          ----------------------------
       用户消息                              |          读 SOUL + MEMORY
         |                                   |          + 最近的对话（默认 20 条）
         v                                   |                |
       读 SOUL.md + MEMORY.md               |                v
       + 关键词挑 1-3 个 memory/*.md         |          一次 LLM 调用
       + 最近 20 条消息                      |                |
         |                                   |                v
         v                                   |          返回 JSON（索引行/文件/日记）
       调 LLM  ->  回复                      |                |
         |                                   |                v
         +--> 追加 user/assistant 到          |          程序校验：
              conversation.jsonl             |          - 路径白名单，不能改 SOUL.md
         +--> state.json 轮数 +1             |          - 禁止 .. / 绝对路径 / 符号链接
         |                                   |          - 字段/模式/长度/单行文本
         +--> 达到 N 轮 ---------------------+                |
                                                               v
                                                   写入 MEMORY.md（追加、去重）
                                                   写入 memory/*.md notes/*.md
                                                   追加 journal/YYYY-MM-DD.md
                                                   轮数清零

       主动问候 proactive.py（无守护进程）
       ------------------------------------
       外部 cron / systemd timer / Windows 计划任务
         --> 读 SOUL + MEMORY + memory 文件 + notes/wants.md + 最近日记 + 今天日期
         --> 一次 LLM 调用
         --> 输出一句主动问候（只读，不改文件）
```

### 模块职责

| 模块 | 职责 |
| --- | --- |
| `memory.py` | `BotHome` 读写接口；`validate_write_path` 白名单；`validate_consolidation` / `apply_consolidation`；关键词选择记忆主题 |
| `llm.py` | 读取 `OPENAI_*` 环境变量；用 `urllib.request` 调 OpenAI 兼容接口；`--mock` 确定性 stub（chat / consolidate / proactive）；`parse_json_object` 容错解析 |
| `chat.py` | 组装 system prompt 与消息；`run_turn` 记录对话、计数、触发整理；`consolidate` / `consolidate_and_reset` |
| `proactive.py` | 组装主动问候提示词（人格 + 记忆 + 想要 + 日记 + 日期），生成一句问候 |
| `forget.py` | 在所有记忆存储里按字面预览/删除某个词；复查残留；`SOUL.md` 与 `conversation.jsonl` 只警告不改 |
| `audit.py` | 只读检查记忆 home 完整性：缺少必需文件、索引行重复/无日期、断开/不安全指针、空/超大/孤儿文件、日记文件名；不写任何文件 |
| `i18n.py` | 语言解析（`--lang` > `COMPANION_LANG` > `zh`）与内置中英文界面文案、提示词 |
| `server.py` | `GET /` 单页 UI、`GET /api/state`、`POST /chat`、`POST /consolidate`；默认只监听 `127.0.0.1` |
| `__main__.py` | argparse 子命令与参数 |

### 主动问候的外部触发示例

程序不内置守护进程，也不常驻后台；请用系统计划任务触发：

Linux cron（每天 9:00，示例路径和 key 请替换）：

```cron
0 9 * * * cd /path/to/companion-memory-kit && OPENAI_BASE_URL=https://api.deepseek.com/v1 OPENAI_API_KEY=sk-你的key OPENAI_MODEL=deepseek-chat /usr/bin/python3 -m companion_memory proactive >> proactive.log 2>&1
```

Windows 计划任务（示例，确保 `python` 可用；也可以用「任务计划程序」图形界面）：

```powershell
schtasks /Create /TN "CompanionProactive" /SC DAILY /ST 09:00 /TR "python -m companion_memory proactive --home C:\path\to\companion-memory-kit\bot_home"
```

建议把输出重定向到日志，或自己接一个通知渠道；记得在任务的工作目录里运行，或用 `--home` 指定绝对路径。

---

## 安全与隐私

- **本地优先**：记忆是 `bot_home/` 下的纯文本 Markdown，你可以直接查看、备份、修改或删除；没有数据库、没有云同步、没有遥测。
- **自动保存前先告知**：技能协议要求 agent 在第一次自动写入记忆前，用一两句话告诉用户会保存什么（home 下纯文本 Markdown 文件里的长期事实、计划与偏好）、这些文件只在本地且可读可改可删，以及如何停止或删除（用 `forget`，或删掉整个 home）；用户拒绝时不要自动保存。
- **白名单写入**：`consolidate` 只能写 `MEMORY.md`（追加索引行）、`memory/*.md`、`notes/*.md`、`journal/YYYY-MM-DD.md`。**没有任何写入路径可以修改 `SOUL.md`**，人格只由人手动编辑。路径校验会拒绝 `..`、绝对路径、反斜杠、符号链接和非法文件名；先完整校验再写入，校验失败不会落盘。
- **忘记请求**：用户说「忘掉 X」时，协议要求先清 `MEMORY.md`、`memory/*.md`、`journal/*.md`、`notes/*.md` 所有文件里的相关内容，再向用户确认已经删掉。CLI 命令 `forget` 为这些记忆存储实现了这一点：默认预览匹配行，加 `--yes` 才删除并复查残留；`SOUL.md` 和 `conversation.jsonl` 永远不会被它修改（只会打印警告）。
- **完整性审计**：`audit` 是纯只读命令，不会写入、修改或删除任何文件，也不会创建目录；它只用标准库在本地扫描 `SOUL.md`、`MEMORY.md`、`memory/*.md`、`notes/*.md`、`journal/*.md`，不联网。指针检查只针对 `MEMORY.md` 索引，避免把文档里的示例路径误报为断链。
- **聊天记录不含默认密钥**：API key 只从 `OPENAI_API_KEY` 读取，不写入文件，不打印在错误信息里；HTTP 错误只附带响应体片段。`.gitignore` 忽略 `.env`、`.env.*`、`*.key`、`*.pem`、`bot_home/.secrets/`、运行时的 `conversation.jsonl` / `state.json` 和日志。
- **真实模型会收到上下文**：不加 `--mock` 时，请求会发送当前人格、记忆和最近对话到 `OPENAI_BASE_URL` 指向的服务。请不要在 `SOUL.md`、`MEMORY.md`、memory、notes、journal 或聊天里放身份证号、银行卡、密码、精确住址等敏感信息；也不要放别人的隐私。`--mock` 不会联网，所有测试也都离线运行。
- **网页服务没有鉴权**：默认只绑定 `127.0.0.1`，适合本机单人使用。不要用 `--host 0.0.0.0` 暴露到不可信网络（程序会打印警告）；它会拒绝非 `application/json` 的 POST、跨站 Origin（防浏览器 CSRF），以及绑定 `127.0.0.1` 时非本机的 `Host` 头（防 DNS rebinding），但没有登录、HTTPS 或限流。
- **记忆投毒与提示词注入**：`consolidate` 会让模型写入记忆文件，理论上恶意对话可能诱导它写入不当内容或指令。人格 `SOUL.md` 不会被改，但建议定期检查 `bot_home/` 的改动（尤其公开演示或多人共用时），把记忆更新当作需要 review 的变更。
- **无静态加密**：文件以明文保存；如果电脑是多人共用或可能丢失，请用系统磁盘加密和账户权限保护。
- **示例数据是虚构的**：`bot_home/` 里的「小满」「阿澈」「团子」和日期都是示例，请换成你自己的设定；公开仓库里不要提交真实聊天记录。

---

## 已知限制

这是骨架和教学参考，不是可直接上线的产品：

- 不含部署方案、多用户/账户体系、手机端、内容审核/安全过滤器、限流、鉴权、监控告警。
- 检索只是简单关键词匹配（中文双字切分 + 英文单词），没有向量检索、语义召回或重排；同义表达可能漏掉，没命中时只能回退到 `memory/notes.md`。
- `consolidate` 的效果取决于模型；输出格式不合规或路径不合法时会被严格拒绝并跳过本次整理，下一轮再试；没有自动修复重试或人工审核队列。
- 文件写入没有跨进程锁和事务：服务端只在单进程内用锁串行处理请求；多个进程同时写同一个 `bot_home/` 可能导致内容交错或中断时留下半截文件。
- 没有流式输出、没有长期历史归档压缩、没有上下文窗口超限保护；如果 `SOUL.md` / `MEMORY.md` / 主题文件本身很大，仍可能超出模型上下文。
- `proactive` 不常驻，也没有「是否已经问候过」的去重或频率限制，需要外部计划任务自行控制。
- 没有打包配置（`pyproject.toml` / `pip install`），请在仓库根目录以 `python -m companion_memory` 运行。
- 真实 API 兼容性只覆盖基础 Chat Completions 字段（`model` / `messages` / `temperature`）；没有对各家服务做端到端联网测试，测试全部基于 mock 和打桩的 `urllib`。
- 离线测试在 CI（GitHub Actions，Ubuntu × Python 3.10–3.13）里跑，另在 Windows 上用 Python 3.12.8 跑通过；代码按 Python 3.10+ 标准库编写；Windows 无符号链接权限时符号链接拒绝测试会自动跳过。
- 命令行提示、网页 UI、提示词和错误信息支持中文（默认）与英文（`--lang en` / `COMPANION_LANG=en`）；暂不支持其他语言。

---

## 灵感来源

灵感来源：Orca bot 的文件式记忆（SOUL/MEMORY/notes/journal）模式，作者砚。

---

MIT License，见 [LICENSE](LICENSE)。
