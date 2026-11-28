# gflow-cli（Ego 浏览器版）：Google Flow 的 MCP 服务器与命令行工具

[English](README.md) | **简体中文**

> **本仓库是 [`ffroliva/gflow-cli`](https://github.com/ffroliva/gflow-cli) 的维护分支（Fork），原生新增 Ego 浏览器（`ego lite`）支持。**
> 通过 `ego-browser` 的 TaskSpace SDK 直接驱动你正在运行且已登录 Google Flow 的 **`ego lite`** 会话——无需安装 Google Chrome、无需下载 Playwright Chromium、无需导出 Cookie——同时 100% 保留上游 Chrome / Playwright / Patchright 的全部功能与兼容性。

[![Fork Release](https://img.shields.io/github/v/release/tiqovo/gflow-cli?include_prereleases&label=fork%20release)](https://github.com/tiqovo/gflow-cli/releases)
[![Browser: Ego (ego lite)](https://img.shields.io/badge/browser-Ego%20(ego%20lite)-6e40c9)](docs/AUTHENTICATION.md)
[![Upstream: ffroliva/gflow-cli](https://img.shields.io/badge/upstream-ffroliva%2Fgflow--cli-blue)](https://github.com/ffroliva/gflow-cli)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Status: beta](https://img.shields.io/badge/status-beta-blue.svg)](docs/PROJECT_STATUS.md)

> **gflow-cli 是一个开源的 MCP 服务器与命令行工具，用于自动化 [Google Flow](https://labs.google/fx/tools/flow)。** 它可以在 Claude Code、Claude Desktop、Cursor、Codex、VS Code、Antigravity 或终端中生成 Veo 3.1 / Omni 视频以及 Nano Banana / Imagen 图片，费用计入你自己 Google 账号的 Flow 积分（MIT 许可，支持 macOS、Windows 和 Linux）。
>
> **安装注意：** 上游 PyPI 上的 `gflow-cli`（即直接 `uv tool install gflow-cli`）**不包含** Ego 浏览器支持。请从本仓库的 [GitHub Releases](https://github.com/tiqovo/gflow-cli/releases) 或 Git 仓库安装（详见下文[安装本 Fork（Ego 浏览器版）](#安装本-forkego-浏览器版)）。

本项目是独立项目，与 Google 无关联。它通过 Ego 浏览器或真实 Chrome 窗口驱动你自己已登录的 Flow 会话，因此 Google 的条款适用于你的账号：请阅读 [DISCLAIMER](DISCLAIMER.md) 和 [ACCOUNT_SAFETY](docs/ACCOUNT_SAFETY.md)。

## gflow-cli 概览

| | |
|---|---|
| **它是什么** | 一个 Python 包，同时是 Google Flow 的命令行工具（`gflow`）和 MCP 服务器（`gflow mcp run`、`gflow serve`） |
| **Fork 核心增强** | 基于 `ego-browser` TaskSpace 的原生 **Ego 浏览器（`ego lite`）**引擎（`BrowserEngine.EGO`）+ 视频超分导出稳定性修复 |
| **面向 Agent** | **29 个 MCP 工具**，外加资源与提示词，支持 stdio 与 Streamable HTTP；上游已在[官方 MCP Registry](https://registry.modelcontextprotocol.io/) 中登记为 `io.github.ffroliva/gflow-cli` |
| **面向终端** | 70 多个命令，退出码有明确语义，大多数支持 `--json` 输出；`gflow --help --json` 可为 Agent 输出完整命令树 |
| **视频模型** | Veo 3.1 Lite、Fast 和 Quality；Omni Flash 和 Omni 1.2 Flash（最长 15 秒，最多 7 张参考图） |
| **图片模型** | Nano Banana 2.1、Nano Banana Pro、Nano Banana 2 Lite、Imagen 4 |
| **适用客户端** | Claude Code（插件）、Claude Desktop、Cursor、VS Code、Codex、Antigravity、任意 MCP 客户端、Shell 脚本与 CI |
| **费用** | 工具免费，MIT 许可。视频消耗你自己的 Flow 积分；图片不消耗积分（计入每日图片配额） |
| **上游基线** | 基于 [`ffroliva/gflow-cli`](https://github.com/ffroliva/gflow-cli) `v0.107.0`（[更新日志](CHANGELOG.md)）；通用修复已按规范回馈上游 |

## 本 Fork 新增特性（Ego 浏览器版）

为什么不只是“给 `--browser` 加个路径参数”？因为在桌面端运行着 `ego lite.app` 时，它已经占用了单实例 Mach 服务锁（`com.citrolabs.ego.lite.ego-browser`），若再让 Playwright 启动第二个有头实例，会直接握手超时（`TimeoutError`），也无法共享当前已登录会话。本 Fork 通过 `ego-browser nodejs` 在运行中的 `ego lite` 内开启隔离 **TaskSpace**，直接复用你的活跃登录态。

| 模块 | 本 Fork 相比上游 `ffroliva/gflow-cli` 的增强 | 上游状态 |
|---|---|---|
| **原生 Ego TaskSpace 引擎（`BrowserEngine.EGO`）** | 完整的 Playwright 兼容异步引擎（[`_ego_engine.py`](src/gflow_cli/api/_ego_engine.py) + [`_ego_bridge.mjs`](src/gflow_cli/api/_ego_bridge.mjs)）：在运行中的 `ego lite` 默认配置上通过隔离 TaskSpace 执行 Fetch 拦截、可见性与 `fill()` 对齐、稳定几何位置滚动点击与网络响应监听。 | 本 Fork 独有（依赖本地 `ego lite` / `ego-browser` 运行环境） |
| **Ego 登录、体检与回退** | 支持 `--browser ego`、`GFLOW_CLI_BROWSER_ENGINE=ego`、`GFLOW_CLI_AUTH_BROWSER=ego`、`GFLOW_CLI_EGO_CLI` / `GFLOW_CLI_EGO_BINARY`、`gflow doctor` Ego 状态检查，以及 `ego lite` 未运行时的 Playwright `executable_path` 回退。 | 本 Fork 独有 |
| **视频超分导出修复** | 打开下载菜单前等待 `as29s` 剪辑详情 hydration 就绪、菜单项延迟出现时自动重试点击、将 720p/1080p MP4 默认导出超时由 `120s` 提升至 `240s`，并将 `PUBLIC_ERROR_UNUSUAL_ACTIVITY` 正确识别为 `WafRejectionError`。 | 通用部分已拆分为上游 PR：[#1563](https://github.com/ffroliva/gflow-cli/pull/1563) · [#1564](https://github.com/ffroliva/gflow-cli/pull/1564) |
| **100% 兼容上游用法** | 不设置 `GFLOW_CLI_BROWSER_ENGINE`（或设为 `playwright` / `patchright`）即可无缝切回标准 Chrome / Playwright 链路。 | 与上游一致 |

## gflow-cli 能做什么？

- **生成视频**：文生视频、带首尾帧的图生视频，以及参考图生视频，支持 Veo 3.1 和 Omni（`gflow video t2v | i2v | r2v`，或用 `gflow video generate` 自动推断模式）。
- **制作长视频**：`gflow video extend --segments N` 可突破 Flow 的 8 秒单段限制并保持连续衔接；`gflow video chain` 通过首尾帧串联多镜头；`gflow scene create` 在服务器端免费拼接片段。
- **生成图片**：文生图与图生图，每次 1–4 张，支持五种画面比例（`gflow image t2i | i2i`）。
- **保持角色一致**：`gflow character create` 创建可复用的 Flow 角色（面部、身体、声音），提示词中可直接 `@Name` 引用。
- **超分与高清导出**：视频支持 4K（账号支持时）、1080p、720p 或 GIF；图片支持超分至 2K，Ultra 套餐支持 4K。
- **批处理和流水线**：JSON 批量生成且后续条目可引用前序产物（`gflow run`）；按清单生成多场景影片（`gflow movie run`）；持久化 Agent Mode 指令卡（`gflow instructions`）。
- **改写提示词**：`--tool creative-director` 及另两个内置提示词工具（`reverse-engineer`、`storyboard`），或自定义工具（[TOOLS](docs/TOOLS.md)）。
- **跟踪花费和媒体**：查询 Veo 积分余额（`gflow credits`）、本地媒体库（`gflow data`）、健康预检（`gflow doctor`），支持直存 S3、MinIO 或 Google Cloud Storage。

上游规划中的功能见 [ffroliva/gflow-cli#1367](https://github.com/ffroliva/gflow-cli/issues/1367)；本 Fork 相关问题或建议欢迎提在 [tiqovo/gflow-cli/issues](https://github.com/tiqovo/gflow-cli/issues)。

## 安装本 Fork（Ego 浏览器版）

> **重要提示：** 直接执行 `uv tool install gflow-cli` 会从上游 PyPI 安装，**不包含** Ego 浏览器支持。请通过下方本仓库 Release wheel、Git 分支或本地源码安装，并显式锁定 `playwright==1.61.0`。

### 方式一 · 从 GitHub Release 安装（推荐）

```bash
uv tool install --force --with playwright==1.61.0 \
  https://github.com/tiqovo/gflow-cli/releases/download/ego-v0.107.0/gflow_cli-0.107.0-py3-none-any.whl
```

### 方式二 · 直接从 GitHub `develop` 分支安装最新提交

```bash
uv tool install --force --with playwright==1.61.0 \
  "git+https://github.com/tiqovo/gflow-cli.git@develop"
```

### 方式三 · 从本地克隆仓库安装

```bash
git clone https://github.com/tiqovo/gflow-cli.git
cd gflow-cli
uv tool install --force --with playwright==1.61.0 .
```

> **为什么要加 `--with playwright==1.61.0`？** `uv tool install <本地路径或URL>` **会忽略 `uv.lock`**，按 `pyproject.toml` 的宽泛范围解析依赖，可能装上未测过的 Playwright 小版本导致生成静默卡住。显式指定 `--with playwright==1.61.0` 可确保驱动版本与锁文件一致。安装后可用 `uv tool run --from gflow-cli python -c "import importlib.metadata as m; print(m.version('playwright'))"` 检查。

## 快速上手（Ego 浏览器模式）

**安装之前**，请确认你具备：

- Python 3.11 或更高版本（`uv tool install` 会自动准备）和 [`uv`](https://docs.astral.sh/uv/getting-started/installation/)；
- 正在运行 **Ego 浏览器（`ego lite`）**，且默认配置已登录 [flow.google.com](https://flow.google.com)，同时终端可执行 `ego-browser`（或位于 `~/.local/bin/ego-browser`，或通过 `GFLOW_CLI_EGO_CLI` 指定）；
- 拥有 Flow 权限且在 [Google 提供 Flow 服务的地区](https://support.google.com/flow/answer/16353544) 内的 Google 账号。

```bash
# 1 · 配置环境变量（建议写入 ~/.zshrc 或 $GFLOW_CLI_HOME/.env）
export GFLOW_CLI_BROWSER_ENGINE=ego
export GFLOW_CLI_AUTH_BROWSER=ego
export GFLOW_CLI_WIRE_READS=0          # 可选：所有读取均走运行中的 Ego 会话

# 2 · 绑定并校验运行中的 Ego 登录态（无需安装 Chrome，无需下载 Chromium）
gflow auth login --browser ego         # 通过 TaskSpace 复用运行中 ego lite 的默认登录态
gflow auth status
gflow credits user                     # 查询 Veo 积分余额（不消耗积分）
gflow doctor                           # 预检：含 Ego CLI 与浏览器可用性检查

# 3 · 开始生成
gflow image t2i "a hot air balloon over Tokyo at sunrise"
gflow video t2v "Slow cinematic push-in on a sunlit forest clearing" --aspect 16:9
# 或超分视频片段（包含本 Fork 的 hydration 等待与 240s MP4 导出超时修复）：
gflow video upscale <media-id> --scale 720p
```

### Ego 专属环境变量速查

| 变量 | 可选值 / 默认值 | 说明 |
|---|---|---|
| `GFLOW_CLI_BROWSER_ENGINE` | `playwright`（默认）\| `patchright` \| `ego` | 设为 `ego` 时通过 `ego-browser` TaskSpace 驱动运行中的 `ego lite`。 |
| `GFLOW_CLI_AUTH_BROWSER` | `auto`（默认）\| `chrome` \| `ego` \| `internal` | `gflow auth login` 省略 `--browser` 时的默认策略。 |
| `GFLOW_CLI_WIRE_READS` | `1`（默认）\| `0` | 可选：设为 `0` 时余额与目录读取全部走当前 Ego 会话。 |
| `GFLOW_CLI_EGO_CLI` | 路径（自动探测 `PATH` 与 `~/.local/bin/ego-browser`） | 手动指定 `ego-browser` NodeJS SDK CLI 可执行文件路径。 |
| `GFLOW_CLI_EGO_BINARY` | 路径（可选） | 手动指定 `ego lite` 桌面程序路径（用于 Playwright `executable_path` 回退模式）。 |

完整配置与认证机制细节见 [docs/CONFIGURATION.md](docs/CONFIGURATION.md#gflow_cli_browser_engine) 和 [docs/AUTHENTICATION.md](docs/AUTHENTICATION.md)。

## 连接 Claude Code、Cursor、Codex 或 Antigravity

安装本 Fork 并执行一次 `gflow auth login --browser ego` 后，即可向 AI 客户端注册 MCP 服务器。由于 MCP 客户端不会读取你 Shell 当前目录的 `.env`，请将 Ego 环境变量写进客户端配置的 `env` 块或 `$GFLOW_CLI_HOME/.env`：

```json
{
  "mcpServers": {
    "gflow": {
      "command": "gflow",
      "args": ["mcp", "run"],
      "env": {
        "GFLOW_CLI_BROWSER_ENGINE": "ego",
        "GFLOW_CLI_AUTH_BROWSER": "ego",
        "GFLOW_CLI_WIRE_READS": "0"
      }
    }
  }
}
```

| 客户端 | 配置方式 |
|---|---|
| **Claude Code** | 在本地克隆的仓库目录中运行 `/plugin marketplace add .`，然后 `/plugin install gflow@gflow-cli`（注册 MCP 服务器及 `gflow-cli`、`video-production` 技能） |
| **Claude Desktop** | `gflow mcp setup`（并在配置 `env` 或 `$GFLOW_CLI_HOME/.env` 中写入 `GFLOW_CLI_BROWSER_ENGINE=ego`） |
| **Cursor** | `gflow mcp setup --target cursor` |
| **VS Code** | `gflow mcp setup --target vscode` |
| **Codex** | 技能：在克隆仓库中运行 `codex plugin marketplace add .`，再 `codex plugin add gflow@gflow-cli`；MCP：将 `gflow mcp run` 注册为 stdio 服务器 |
| **任意 MCP 客户端** | 命令 `gflow`，参数 `mcp run`（stdio）；或用 `gflow serve` 在 `/mcp` 提供 Streamable HTTP |
| **OpenAI SDK 代码** | 运行 `gflow serve`，设置 `base_url="http://127.0.0.1:8000/v1"`：`POST /v1/images/generations` 调用 Flow 图片模型，返回 `b64_json`（[docs/MCP.md](docs/MCP.md#openai-compatible-image-endpoint)） |

如需硬性禁止 Agent 花费 Veo 积分，请注册 `gflow mcp run --no-spend`，此时消耗积分的工具根本不会被注册。完整文档：[docs/MCP.md](docs/MCP.md)。

## 标准 Chrome / Playwright 用法（上游模式）

如果你希望使用系统 Google Chrome 或 Playwright Chromium（或在没有 Ego 浏览器的机器上运行），只需保持 `GFLOW_CLI_BROWSER_ENGINE` 未设置（默认 `playwright`）：

```bash
# 如不使用系统 Chrome，首次需下载一次 Playwright Chromium（约 150 MB）：
uv tool run --from gflow-cli playwright install chromium

# 需要代理（例如 Clash）时，先设置 GFLOW_CLI_BROWSER_PROXY=http://127.0.0.1:7897
gflow auth login --browser chrome

# 检查状态与生成
gflow auth status
gflow capabilities          # 检查本机支持哪些能力（不访问 Flow）
gflow models list           # 列出模型、别名、时长（不访问 Flow）
gflow image t2i "a hot air balloon over Tokyo at sunrise"
gflow character create --project <project-id> --name "Aria" --face-prompt "..." --body-prompt "..."
```

输出默认保存在 `$GFLOW_CLI_OUTPUT_DIR`（通常是 `~/Downloads/gflow-cli`），也可通过 [`GFLOW_CLI_STORAGE_URI`](docs/EXTERNAL_STORAGE.md) 写入 S3、MinIO 或 Google Cloud Storage。

要把单个结果保存到指定路径，请用 `--out-file PATH`（如 `gflow image t2i "..." --out-file hero.png`）；`-o/--output` 用于切换输出格式（`json|table|id`），详见 [USAGE](docs/USAGE.md#gflow-image-t2i)。

需要按退出码分支的脚本可设置 `GFLOW_CLI_EXIT_CODES=2` 开启稳定核心退出码（0 成功、1 错误、2 用法错误、3 认证、130 中断），详见 [ERRORS：稳定核心](docs/ERRORS.md#exit-codes-the-stable-core-opt-in-in-this-release)。

完整 10 分钟上手指南（含故障排除与多账号切换）：**[USER_GUIDE：Journey 1](docs/USER_GUIDE.md#journey-1--first-time-setup-10-minutes)**。

## 网络与地区

只有在 PyPI、Chromium 下载或 Google 无法直接访问时，才需要阅读本节。gflow-cli 不会改变 Google 对地区的限制，请以 Google 官方页面[在哪些地区可以使用 Google Flow](https://support.google.com/flow/answer/16353544)为准。

**1. 软件包镜像。** 让 uv 使用 PyPI 镜像源地址：

```bash
uv tool install --default-index <PyPI 镜像源地址> --force --with playwright==1.61.0 \
  "git+https://github.com/tiqovo/gflow-cli.git@develop"
# 也可以通过环境变量 UV_DEFAULT_INDEX 指定镜像源
```

**2. 浏览器代理与出口一致性。** 如果走本地代理（如 Clash 监听 `http://127.0.0.1:7897`），在登录和调用前设置 `GFLOW_CLI_BROWSER_PROXY=http://127.0.0.1:7897`（写入 `$GFLOW_CLI_HOME/.env` 或 MCP `env`）以及进程环境变量 `HTTPS_PROXY=http://127.0.0.1:7897`。注意代理 URL 不支持携带 `user:pass@` 凭据。在 Ego 模式下，网络请求同样直接复用运行中 `ego lite` 的网络出口，请确保登录与日常生成出口一致。完整规则：[docs/USER_GUIDE.md](docs/USER_GUIDE.md#15-behind-a-proxy-or-a-package-mirror)。

## gflow-cli 支持哪些 Google Flow 模型？

`gflow models list` 会列出已安装版本支持的全部模型（包括低优先级的 Veo 3.1 Lite：`veo-lite-lp`），不访问 Flow。其中的 `retires on` 列显示 Flow 已宣布将停用的模型。

| 类型 | 模型 | 别名 | 最长时长 / 参考图 |
|---|---|---|---|
| 视频 | Omni 1.2 Flash | `omni-1.2` | 15 秒，7 张参考图 |
| 视频 | Omni Flash (1.1) | `omni-flash` | 10 秒，7 张参考图；Flow 将于 2026-12-05 停用 |
| 视频 | Veo 3.1 Quality | `veo-quality` | 8 秒；Flow 将于 2026-12-05 停用 |
| 视频 | Veo 3.1 Fast | `veo-fast` | 8 秒，3 张参考图；Flow 将于 2026-12-05 停用 |
| 视频 | Veo 3.1 Lite | `veo-lite` | 8 秒，3 张参考图 |
| 图片 | Nano Banana 2.1 | `nano2` | 10 张参考图 |
| 图片 | Nano Banana Pro | `nano-pro` | 10 张参考图 |
| 图片 | Nano Banana 2 Lite | `nano2-lite` | 3 张参考图 |
| 图片 | Imagen 4（不在 Flow 自己的菜单中） | `imagen4` | 3 张参考图 |

对于 Flow 将于 2026-12-05 停用的三个模型，请改用 `veo-lite` 或 `omni-1.2`（[已知问题](KNOWN_ISSUES.md#flow-retires-omni-11-flash-veo-31-fast-and-veo-31-quality-on-2026-12-05)）。

视频支持 16:9 和 9:16；图片支持 16:9、4:3、1:1、3:4 和 9:16。你的账号能看到哪些模型和时长取决于你的 Flow 套餐；`gflow capabilities` 会报告当前安装能驱动的功能。

## gflow-cli 如何保护我的 Flow 积分和账号？

- **只有视频消耗积分。** 生成图片不消耗积分（计入每日图片配额），场景拼接免费。
- **零扣费安全模式。** `gflow mcp run --no-spend` 不会注册任何消耗积分的工具，因此 Agent 根本无法调用它们。
- **多片段运行先看费用。** `video chain`、`video extend` 和 `movie run` 支持 `--dry-run`，只显示计划而不提交；`chain` 和 `extend` 在花费积分前会先询问。
- **绝不重复扣费。** 计费请求只发送一次，绝不自动重试；`gflow run --resume` 只重新生成本地媒体库中还没有的条目。
- **每个错误都说明是否扣费。** 错误信息带有 `charged: yes | no | maybe` 和 `next_action`（`retry`、`reauth`、`reconcile`），在命令行的 `--json` 输出和 MCP 回复中都有（[ERRORS](docs/ERRORS.md)）。
- **节奏接近真人。** gflow 驱动真实的 Ego 或 Chrome 浏览器，交互时间随机化，提交有节奏控制。不轮换 IP，除非自行设置不使用代理，默认不伪造指纹（[ACCOUNT_SAFETY](docs/ACCOUNT_SAFETY.md)）。
- **出错时明确报告。** 当 Flow 的界面发生变化时，运行会以专门的退出码停止（选择器失效为退出码 23），而不是去猜测。

## gflow-cli 与其他 Google Flow 自动化工具相比如何？

根据各项目自己的 README 于 2026-11-25 比较。“—”表示该 README 未说明。

| | gflow-cli（本 Fork） | [GTAI-1/flow-mcp](https://github.com/GTAI-1/flow-mcp) | [ByteLandTechnology/flow-mcp](https://github.com/ByteLandTechnology/flow-mcp) | [kodelyx/flow-agent](https://github.com/kodelyx/flow-agent) | [swissmarley/gflow-cli](https://github.com/swissmarley/gflow-cli) | [crisng95/flowkit](https://github.com/crisng95/flowkit) |
|---|---|---|---|---|---|---|
| 使用方式 | 命令行和 MCP 服务器（29 个工具），两者一致性由 CI 保证 | MCP 服务器、本地网页面板 | MCP 服务器 | 命令行、MCP 服务器（5 个工具）、OpenAI 兼容 REST API | 命令行 | Chrome 扩展、本地 REST API、仪表盘 |
| 浏览器引擎 | **Ego（`ego lite` TaskSpace）**、系统 Chrome、Playwright/Patchright | — | — | Chrome 扩展 | — | Chrome 扩展 |
| 安装 | Release wheel / Git（`uv tool install --with playwright==1.61.0 ...`） | git clone，npm 构建 | npm、二进制文件 | 克隆、`pip install -e`、未打包 Chrome 扩展、桥接进程 | npm | git clone，加载未打包扩展 |
| 官方 MCP Registry | 上游已登记（`io.github.ffroliva/gflow-cli`） | — | — | — | 无 MCP | 无 MCP |
| 通过 HTTP 提供 MCP | 是（`gflow serve`） | — | — | SSE（见其 `docs/MCP_GUIDE.md`） | 无 MCP | 无 MCP |
| macOS / Windows / Linux | 全部支持（Ego TaskSpace 已在 macOS 实测） | macOS、Windows | 全部支持 | — | — | macOS、Linux；Windows 通过 WSL 或 Git Bash |
| 许可证 | MIT | — | MIT | MIT（README 说明；仓库中无许可证文件） | MIT | MIT |
| 视频、图片、首尾帧、参考图 | 是 | 是 | 是 | 文生视频、图生视频、文生图 | 是 | 是 |
| 延长到 8 秒以上 | 是 | 是 | 是 | — | 是（最长 148 秒） | — |
| 角色 | 是 | 是，可编辑 | 是，可编辑 | — | 是 | 是 |
| 超分 / 高清导出 | 视频 4K/1080p/720p，图片 2K/4K | 1080p、2K | — | — | 2K、4K | 图片 2K/4K 导出；视频超分尚未移植 |
| OpenAI 兼容 API | 图片（`gflow serve` 上的 `POST /v1/images/generations`）；视频计划中（[#1365](https://github.com/ffroliva/gflow-cli/issues/1365)） | — | — | 是 | — | — |
| 禁止 Agent 花费积分（`--no-spend`） | 是 | — | — | — | — | — |
| 每个错误都带 `charged` 字段 | 是 | — | — | — | — | — |
| 单次调用积分上限 | 是（`--max-credits`，读取 Flow 报价） | 是（`max_credits`） | — | — | — | — |
| 视频编辑（基于已有视频改绘） | 是（`video edit`，flow.google.com） | 是 | 是 | — | — | — |
| 旁白音频与字幕 | 是（`audio narrate`、`video captions` `.srt`） | 是 | — | — | — | 仅旁白 |
| 拼接片段 | 是，服务器端（`scene create`）或本地配乐旁白（`video assemble`） | 是 | — | — | 是（scene） | 是 |

## 常见问题

### 为什么要使用本 Fork 而不是上游原版？

如果你日常已经在用 **Ego 浏览器（`ego lite`）**，想免装 Chrome、免下载 Playwright Chromium、免导出 Cookie，直接通过 `ego-browser` TaskSpace 复用已登录的 Flow 会话，或者想立即用上视频超分 hydration / 超时 / WAF 修复，选择本 Fork 即可。如果只用系统 Chrome / Playwright，本 Fork 与上游 `ffroliva/gflow-cli` 完全一致（通用修复也已提交 PR 回馈上游）。

### gflow-cli 是 Google 官方工具吗？

不是。它是一个独立的、MIT 许可的项目，驱动的是你自己已登录的 Google Flow 会话。

### 它是 npm 或 JSR 上的 gflow-cli 包吗？

不是。这是 PyPI 上 `ffroliva/gflow-cli` 的 Python 版及其 Ego 浏览器增强 Fork（`tiqovo/gflow-cli`），不是 npm/JSR 上的同名包。

### 需要 Gemini 或 Vertex AI 的 API 密钥吗？

不需要。gflow-cli 使用的是你 Google 账号的 Flow 访问权限和 Flow 积分，而不是按量计费的 API。

### 需要付费吗？

工具本身免费。生成视频消耗你的 Flow 积分；生成图片不消耗积分，但计入每日图片配额。

### AI Agent 会不经询问就花掉我的积分吗？

注册 `gflow mcp run --no-spend` 时不会：消耗积分的工具根本不会被注册。Claude Code 插件默认也处于禁用状态。

### 能在无头环境或服务器上运行吗？

登录时需要一次图形界面（或活跃的 `ego lite` 会话）。生成过程驱动真实的 Chrome 窗口（Linux 服务器可用 Xvfb）或活跃的 Ego TaskSpace。视频的纯 HTTP 传输被 Google reCAPTCHA 阻挡（见[架构与当前限制](#架构与当前限制)）。

### 除了 labs.google，它也支持 flow.google.com 吗？

支持。它可以自动识别账号所在域名并选择对应驱动。在 `flow.google.com` 上支持文生视频、基于本地文件的图生视频与参考图生视频、Nano Banana 生图、单段延长、图片和视频超分以及 `@Name` 角色引用。

### 需要哪个 Python 版本？

Python 3.11 或更高版本，`uv tool install` 会自动处理。

## 示例

一条命令，得到真实的 Flow 输出。左：`gflow image t2i` 在你的媒体库中生成一张写实场景图。右：帧间变换。

![gflow-cli 示例：文生图，以及前后对比的帧间变换](https://raw.githubusercontent.com/ffroliva/gflow-cli/main/docs/assets/examples.webp)

## 演示

![gflow image t2i 运行一个 9:16 提示词，输出 structlog 日志，并把 PNG 写入磁盘](https://raw.githubusercontent.com/ffroliva/gflow-cli/main/docs/assets/example-run.gif)

在已登录的 Flow 账号配置（profile）上运行一次 `gflow image t2i "..." --aspect 9:16 --model nano2`。终端实时输出本次运行的 `structlog` JSON 日志，然后列出写入的 PNG 文件。

## 文档

[**docs/INDEX.md**](docs/INDEX.md) 是全部文档的总索引（英文）。快速链接：

**使用数据：** gflow 在本地保存使用计数，并在交互式提示后（欧盟/欧洲经济区需明确同意）上传不含标识符的每周汇总数据。见[隐私说明](docs/TELEMETRY.md)和[如何关闭](docs/TELEMETRY.md#turn-usage-uploads-off-or-on)。

| 主题 | 阅读 |
|---|---|
| 🎯 **入门** | [User Guide](docs/USER_GUIDE.md) · [Usage](docs/USAGE.md) · [Configuration](docs/CONFIGURATION.md) |
| 🧭 **Ego 浏览器配置** | [Ego 引擎参数](docs/CONFIGURATION.md#gflow_cli_browser_engine) · [Ego 认证策略](docs/AUTHENTICATION.md) |
| 💾 **存储和媒体库** | [External Storage](docs/EXTERNAL_STORAGE.md) · [Data Layer](docs/DATA_LAYER.md) |
| 🎭 **角色** | [Characters](docs/CHARACTER.md)，可复用的主体（`gflow character`） |
| 🤖 **Agent 与自动化** | [Instructions](docs/INSTRUCTIONS.md) · [Movie](docs/MOVIE.md) · [Tools](docs/TOOLS.md) · [MCP server](docs/MCP.md) |
| 🔐 **认证和会话** | [Authentication](docs/AUTHENTICATION.md) · [Known issues](KNOWN_ISSUES.md) |
| 🏗️ **内部实现** | [Architecture](docs/ARCHITECTURE.md) · [Security](docs/SECURITY.md) · [Usage data notice](docs/TELEMETRY.md) · [Debugging](docs/DEBUGGING.md) |
| 📦 **版本发布** | [Changelog](CHANGELOG.md) · [Roadmap](ROADMAP.md) · [Release protocol](RELEASE.md) · [Project status](docs/PROJECT_STATUS.md) |
| 🤝 **参与贡献** | [Contributing](CONTRIBUTING.md) · [Development](docs/DEVELOPMENT.md) · [GitHub workflow](docs/GITHUB.md) |

## 面向 AI Agent 和大语言模型

gflow-cli 提供四个 Agent 入口，请选择你的工具最先读取的那个。

| 文件 | 面向 | 工具 |
|---|---|---|
| [**AGENTS.md**](AGENTS.md) | 通用编程 Agent 规范 | Cursor · Codex · Aider · Antigravity · Jules · Devin · Windsurf · Zed · Warp · opencode · Copilot |
| [**CLAUDE.md**](CLAUDE.md) | Claude Code 自动加载的项目记忆 | Claude Code |
| [**llms.txt**](llms.txt) | 供大语言模型阅读的摘要（llmstxt.org 格式） | 粘贴到 ChatGPT、Claude 或 Gemini 中让模型快速了解本项目 |
| [`skills/gflow-cli/SKILL.md`](skills/gflow-cli/SKILL.md) | Claude Code / Agent 技能 | 软链接到 `~/.claude/skills/` |

Agent 也可以直接从命令行读取完整命令树：`gflow --help --json`。

## 架构与当前限制

```text
gflow CLI  →  Provider (可替换)  →  Flow (ui_automation) / Mock (tests)
                                      ├── GFLOW_CLI_BROWSER_ENGINE=ego
                                      │     → _ego_engine.py ↔ _ego_bridge.mjs
                                      │       ↔ ego-browser nodejs TaskSpace ↔ 运行中的 ego lite
                                      └── 默认 (playwright / patchright)
                                            → 有头 Chrome / Chromium 配置目录
                                      ↓
                      flow.google.com (batchexecute) / aisandbox-pa.googleapis.com
```

**浏览器引擎：**
- **`ego`（`BrowserEngine.EGO`，本 Fork 新增）：通过 `ego-browser` 隔离 TaskSpace 驱动运行中的 `ego lite` 默认登录态（`_ego_engine.py` + `_ego_bridge.mjs`），在 Node IPC 之上提供兼容 Playwright 的 `Page`、`Locator`、`Response` 与 `route`/`fetch` 拦截能力。
- **`playwright` / `patchright`（上游默认）**：驱动持久化系统 Chrome 或 Chromium 配置。

**两个 Flow 前端：** Google 正在把账号从 `labs.google` 迁移到 `flow.google.com`（[#639](https://github.com/ffroliva/gflow-cli/issues/639)），程序会根据账号实际域名自动路由。

**目前受阻的部分：** 视频生成的纯 HTTP 传输仍受限于非真实浏览器会话的 HTTP 401 与 Flow 页面级 reCAPTCHA token。详见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 项目状态

**Beta。** 以下核心功能已在 `ui_automation`（Chrome 与 Ego TaskSpace）上运行：

- 图片：`t2i`、`i2i`、upload、upscale 与 batch；
- 视频：`t2v`、`i2v`、`r2v`、`chain`、`extend`、`edit` 与 `upscale`；
- `gflow movie`、`gflow instructions`、`gflow character`、`gflow scene` 与 `--tool` 提示词改写；
- MCP 服务器（`gflow mcp run` / `gflow serve`），CLI 与 MCP 一致性由 CI 严格约束。

完整版本历史见 [CHANGELOG.md](CHANGELOG.md)。

## 上游致谢与支持

本仓库（`tiqovo/gflow-cli`）是 [**`ffroliva/gflow-cli`**](https://github.com/ffroliva/gflow-cli) 的社区维护 Fork。

- **本 Fork 与 Ego 问题反馈**：请在 [tiqovo/gflow-cli/issues](https://github.com/tiqovo/gflow-cli/issues) 提交 Issue。
- **支持上游原作者**：`gflow-cli` 原项目由 Flavio Oliva（`ffroliva`）一人开发维护，且每次上游发版都在真实 Google Flow 上消耗真实 AI 积分实测验证。欢迎赞助支持原作者：

[![Sponsor $5 one-time](https://img.shields.io/badge/☕_赞赏上游原作者-$5_单次-ea4aaa?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/ffroliva/sponsorships?frequency=one-time&amount=5)
[![Sponsor $5 a month](https://img.shields.io/badge/💖_赞助上游原作者-$5_每月-ea4aaa?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/ffroliva/sponsorships?frequency=monthly&amount=5)

## 许可证和法律声明

[MIT 许可证](LICENSE) © 2026 Flavio Oliva（`ffroliva`）及本 Fork 贡献者。MIT 许可证仅涵盖 `gflow-cli` 的代码，不授予对 Flow、Veo 模型输出或任何 Google 服务的权利。你的生成内容受 Google 服务条款约束，详见 [DISCLAIMER](DISCLAIMER.md)。

## 致谢

- [`ffroliva/gflow-cli`](https://github.com/ffroliva/gflow-cli)：本 Fork 所基于的优秀上游项目。
- [`edge-tts`](https://github.com/rany2/edge-tts)：在私有云 API 之上构建社区 SDK 的设计灵感来源。
- [`googleapis/python-genai`](https://github.com/googleapis/python-genai)：官方 Veo SDK。
- [Keysight，*Google Labs – Flow AI with Veo3: A Network Traffic Analysis*](https://www.keysight.com/blogs/en/tech/nwvs/2025/08/04/google-flow-ai-har-analysis)：帮助验证路由模式的独立抓包分析。

---

如果这个 Ego 浏览器增强版帮你节省了时间，欢迎给 [tiqovo/gflow-cli](https://github.com/tiqovo/gflow-cli) 和上游 [ffroliva/gflow-cli](https://github.com/ffroliva/gflow-cli) 点个 ⭐。
