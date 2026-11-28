<!-- mcp-name: io.github.ffroliva/gflow-cli -->

# gflow-cli (Ego Browser Edition): MCP server and CLI for Google Flow

**English** | [简体中文](README.zh-CN.md)

> **Maintained Fork of [`ffroliva/gflow-cli`](https://github.com/ffroliva/gflow-cli) with Native Ego Browser (`ego lite`) Support.**
> Drive an already-running, already-signed-in **Ego browser (`ego lite`)** session via the `ego-browser` TaskSpace SDK — no Google Chrome install, no Playwright Chromium download, and no manual cookie export required — while preserving 100% compatibility with upstream Chrome, Playwright, and Patchright workflows.

[![Fork Release](https://img.shields.io/github/v/release/tiqovo/gflow-cli?include_prereleases&label=fork%20release)](https://github.com/tiqovo/gflow-cli/releases)
[![Browser: Ego (ego lite)](https://img.shields.io/badge/browser-Ego%20(ego%20lite)-6e40c9)](docs/AUTHENTICATION.md)
[![Upstream: ffroliva/gflow-cli](https://img.shields.io/badge/upstream-ffroliva%2Fgflow--cli-blue)](https://github.com/ffroliva/gflow-cli)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Status: beta](https://img.shields.io/badge/status-beta-blue.svg)](docs/PROJECT_STATUS.md)

<!-- Gold sponsors appear here: filled by scripts/ci/update_sponsors.py, empty until there is one. -->
<!-- sponsors-gold:start -->

<!-- sponsors-gold:end -->

> **gflow-cli is an open-source MCP server and command-line tool that automates [Google Flow](https://labs.google/fx/tools/flow).** It generates Veo 3.1 and Omni video and Nano Banana and Imagen images from Claude Code, Claude Desktop, Cursor, Codex, VS Code, Antigravity, or your terminal, billed to your own Google account's Flow credits (MIT, macOS, Windows, and Linux).
>
> **Note:** Upstream PyPI (`uv tool install gflow-cli`) does **not** include the Ego browser engine. To get Ego support, install this fork from [Releases](https://github.com/tiqovo/gflow-cli/releases) or directly from GitHub (see [Install this fork (Ego Edition)](#install-this-fork-ego-edition)).

An independent project, not affiliated with Google. It drives your own signed-in Flow session in Ego browser or a real Chrome window, so Google's terms apply to your account: read the [DISCLAIMER](DISCLAIMER.md) and [ACCOUNT_SAFETY](docs/ACCOUNT_SAFETY.md).

## gflow-cli at a glance

| | |
|---|---|
| **What it is** | One Python package that is both a CLI (`gflow`) and an MCP server (`gflow mcp run`, `gflow serve`) for Google Flow |
| **Fork highlight** | Native **Ego browser (`ego lite`)** engine (`BrowserEngine.EGO`) via `ego-browser` TaskSpaces + video upscale reliability fixes |
| **Agent surface** | **29 MCP tools** plus resources and prompts, over stdio and Streamable HTTP; upstream listed in the [official MCP Registry](https://registry.modelcontextprotocol.io/) as `io.github.ffroliva/gflow-cli` |
| **Terminal surface** | 70+ commands with typed exit codes, most with `--json` output; `gflow --help --json` prints the whole tree for agents |
| **Video models** | Veo 3.1 Lite, Fast and Quality; Omni Flash and Omni 1.2 Flash (up to 15 s, up to 7 reference images) |
| **Image models** | Nano Banana 2.1, Nano Banana Pro, Nano Banana 2 Lite, Imagen 4 |
| **Works with** | Claude Code (plugin), Claude Desktop, Cursor, VS Code, Codex, Antigravity, any MCP client, shell scripts and CI |
| **Cost** | Free and MIT-licensed. Video bills your own Flow credits; images spend no credits (they count against a daily image quota) |
| **Upstream base** | Based on [`ffroliva/gflow-cli`](https://github.com/ffroliva/gflow-cli) `v0.107.0` ([changelog](CHANGELOG.md)); generic fixes are contributed back upstream |

## What this fork adds (Ego Browser Edition)

Why does this fork implement a dedicated `ego` engine instead of simply passing `--executable-path` to Playwright? On macOS/desktop, a running `ego lite.app` already holds the single-instance Mach service lock (`com.citrolabs.ego.lite.ego-browser`), so spawning a second headed browser via Playwright hits `TimeoutError` and cannot share your active session. Driving `ego lite` through `ego-browser nodejs` isolated **TaskSpaces** reuses your live signed-in profile cleanly with zero extra browser downloads.

| Area | What this fork adds over upstream `ffroliva/gflow-cli` | Upstream status |
|---|---|---|
| **Native Ego TaskSpace Engine (`BrowserEngine.EGO`)** | Full Playwright-compatible async adapter ([`_ego_engine.py`](src/gflow_cli/api/_ego_engine.py) + [`_ego_bridge.mjs`](src/gflow_cli/api/_ego_bridge.mjs)) running isolated TaskSpaces inside your live `ego lite` session: Fetch interception, visibility & `fill()` parity, stable geometry scroll/click, and response listeners. | Fork-specific (requires local `ego lite` / `ego-browser` runtime) |
| **Ego Auth, Doctor & Fallback** | `--browser ego`, `GFLOW_CLI_BROWSER_ENGINE=ego`, `GFLOW_CLI_AUTH_BROWSER=ego`, `GFLOW_CLI_EGO_CLI` / `GFLOW_CLI_EGO_BINARY`, `gflow doctor` Ego checks, and `executable_path` fallback when `ego lite` is closed. | Fork-specific |
| **Video Upscale Reliability** | Waits for `as29s` clip hydration before clicking download, retries download menu clicks when menu items render late, raises default MP4 export timeout to `240s` for 720p/1080p clips, and classifies `PUBLIC_ERROR_UNUSUAL_ACTIVITY` as `WafRejectionError`. | Generic fixes submitted upstream: [#1563](https://github.com/ffroliva/gflow-cli/pull/1563) · [#1564](https://github.com/ffroliva/gflow-cli/pull/1564) |
| **100% Upstream Compatibility** | Unset `GFLOW_CLI_BROWSER_ENGINE` (or set `playwright` / `patchright`) and `--browser chrome` works identically to upstream. | Same as upstream |

## What can gflow-cli do?

- **Generate video**: text-to-video, image-to-video with a start and an end frame, and reference-to-video, on Veo 3.1 and Omni (`gflow video t2v | i2v | r2v`, or `gflow video generate` to pick the mode for you).
- **Make long videos**: `gflow video extend --segments N` continues a clip past Flow's 8 s limit with a continuous join, `gflow video chain` links shots frame to frame, and `gflow scene create` stitches clips server-side for free.
- **Generate images**: text-to-image and image-to-image, 1–4 per call, five aspect ratios (`gflow image t2i | i2i`).
- **Keep characters consistent**: `gflow character create` makes a reusable Flow Character (face, body, voice), and prompts can mention it as `@Name`.
- **Upscale**: video to 4K where Flow offers it for the item, 1080p or a GIF; images to 2K, or 4K on an Ultra plan.
- **Run batches and pipelines**: JSON batch runs where a row can build on an earlier row (`gflow run`), multi-scene films from a manifest (`gflow movie run`), and persistent Agent-Mode briefs (`gflow instructions`).
- **Rewrite prompts**: `--tool creative-director` and two other built-in prompt tools (`reverse-engineer`, `storyboard`), or your own ([TOOLS](docs/TOOLS.md)).
- **Track spend and media**: the Veo credit balance (`gflow credits`), a local media catalog (`gflow data`), a health check (`gflow doctor`), and output to S3, MinIO or Google Cloud Storage.

Upstream planned features are tracked in [ffroliva/gflow-cli#1367](https://github.com/ffroliva/gflow-cli/issues/1367); fork-specific issues can be filed at [tiqovo/gflow-cli/issues](https://github.com/tiqovo/gflow-cli/issues).

## Install this fork (Ego Edition)

> **Important:** `uv tool install gflow-cli` pulls from upstream PyPI and does **not** contain Ego browser support. Always install from this fork's GitHub Release wheel, git branch, or local clone with `--with playwright==1.61.0`.

### Option A · Install from GitHub Release wheel (recommended)

```bash
uv tool install --force --with playwright==1.61.0 \
  https://github.com/tiqovo/gflow-cli/releases/download/ego-v0.107.0/gflow_cli-0.107.0-py3-none-any.whl
```

### Option B · Install latest `develop` directly from GitHub

```bash
uv tool install --force --with playwright==1.61.0 \
  "git+https://github.com/tiqovo/gflow-cli.git@develop"
```

### Option C · Install from a local checkout

```bash
git clone https://github.com/tiqovo/gflow-cli.git
cd gflow-cli
uv tool install --force --with playwright==1.61.0 .
```

> **Why `--with playwright==1.61.0`?** `uv tool install <path-or-url>` **ignores `uv.lock`** and resolves dependencies from `pyproject.toml` ranges. Pinning `playwright==1.61.0` keeps the exact browser driver revision tested by `gflow-cli`. Check what you have with `uv tool run --from gflow-cli python -c "import importlib.metadata as m; print(m.version('playwright'))"`.

## 60-second quick start (Ego Browser)

**Before you install**, check that you have:

- Python 3.11 or newer (`uv tool install` fetches it) and [`uv`](https://docs.astral.sh/uv/getting-started/installation/);
- **Ego browser (`ego lite`)** running and signed in to [flow.google.com](https://flow.google.com) in your default profile, plus the `ego-browser` CLI on `PATH` (or `~/.local/bin/ego-browser`, or set `GFLOW_CLI_EGO_CLI`);
- a Google account with Flow access, in a [region where Google offers Flow](https://support.google.com/flow/answer/16353544).

```bash
# 1 · Point gflow at your running Ego browser (add to ~/.zshrc or $GFLOW_CLI_HOME/.env)
export GFLOW_CLI_BROWSER_ENGINE=ego
export GFLOW_CLI_AUTH_BROWSER=ego
export GFLOW_CLI_WIRE_READS=0          # optional: keep all reads inside your running Ego session

# 2 · Verify & bind your running Ego session (no Chrome install or Chromium download needed)
gflow auth login --browser ego         # attaches via ego-browser TaskSpaces and writes profile marker
gflow auth status
gflow credits user                     # Veo credit balance (spends nothing)
gflow doctor                           # pre-flight check including Ego CLI & browser status

# 3 · Generate
gflow image t2i "a hot air balloon over Tokyo at sunrise"
gflow video t2v "Slow cinematic push-in on a sunlit forest clearing" --aspect 16:9
# or upscale a video clip (includes fork's hydration + 240s MP4 export fixes):
gflow video upscale <media-id> --scale 720p
```

### Ego environment variables

| Variable | Values / Default | Purpose |
|---|---|---|
| `GFLOW_CLI_BROWSER_ENGINE` | `playwright` (default) \| `patchright` \| `ego` | Set `ego` to drive your running `ego lite` via `ego-browser` TaskSpaces. |
| `GFLOW_CLI_AUTH_BROWSER` | `auto` (default) \| `chrome` \| `ego` \| `internal` | Default `--browser` strategy for `gflow auth login`. |
| `GFLOW_CLI_WIRE_READS` | `1` (default) \| `0` | Optional: set `0` to route balance/catalog reads through the active Ego browser session. |
| `GFLOW_CLI_EGO_CLI` | Path (auto-detects `PATH` & `~/.local/bin/ego-browser`) | Override path to the `ego-browser` NodeJS SDK CLI binary. |
| `GFLOW_CLI_EGO_BINARY` | Path (optional) | Override path to the `ego lite` desktop executable (used for Playwright `executable_path` fallback). |

See [docs/CONFIGURATION.md](docs/CONFIGURATION.md#gflow_cli_browser_engine) and [docs/AUTHENTICATION.md](docs/AUTHENTICATION.md) for complete reference details.

## How do I connect Claude Code, Cursor, Codex, or Antigravity?

After installing this fork and running `gflow auth login --browser ego`, register the MCP server with your AI client. Pass the Ego environment variables in your MCP server `env` block (MCP clients do not read `.env` from your shell's working directory) or save them into `$GFLOW_CLI_HOME/.env`:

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

| Client | Setup |
|---|---|
| **Claude Code** | From a local clone of this repo: `/plugin marketplace add .` then `/plugin install gflow@gflow-cli` (adds the MCP server plus `gflow-cli` and `video-production` skills) |
| **Claude Desktop** | `gflow mcp setup` (then add `GFLOW_CLI_BROWSER_ENGINE=ego` in config `env` or `$GFLOW_CLI_HOME/.env`) |
| **Cursor** | `gflow mcp setup --target cursor` |
| **VS Code** | `gflow mcp setup --target vscode` |
| **Codex** | Skills: from a clone, `codex plugin marketplace add .` then `codex plugin add gflow@gflow-cli`; MCP: register `gflow mcp run` as a stdio server |
| **Any MCP client** | command `gflow`, arguments `mcp run` (stdio); or `gflow serve` for Streamable HTTP at `/mcp` |
| **OpenAI SDK code** | `gflow serve`, then `base_url="http://127.0.0.1:8000/v1"`: `POST /v1/images/generations` with Flow image models, `b64_json` responses ([docs/MCP.md](docs/MCP.md#openai-compatible-image-endpoint)) |

To guarantee an agent cannot spend Veo credits, register `gflow mcp run --no-spend`, which omits all credit-spending tools. Full setup: [docs/MCP.md](docs/MCP.md).

## Standard Chrome / Playwright quick start (upstream mode)

If you prefer Google Chrome or Playwright Chromium (or are running without Ego browser), unset `GFLOW_CLI_BROWSER_ENGINE` (default `playwright`) and run:

```bash
# Optional one-time Playwright Chromium download (~150 MB) if not using system Chrome:
uv tool run --from gflow-cli playwright install chromium

# Behind a proxy (e.g. Clash)? Set GFLOW_CLI_BROWSER_PROXY=http://127.0.0.1:7897 first
# Details: docs/USER_GUIDE.md#15-behind-a-proxy-or-a-package-mirror
gflow auth login --browser chrome

# Check session & run
gflow auth status
gflow capabilities          # what gflow can drive here: yes/no/partial per capability (no call to Flow)
gflow models list           # image and video models, aliases, durations (no call to Flow)
gflow image t2i "a hot air balloon over Tokyo at sunrise"
gflow character create --project <project-id> --name "Aria" --face-prompt "..." --body-prompt "..."
```

Outputs land under `$GFLOW_CLI_OUTPUT_DIR` (default: `gflow-cli` in your platform's Downloads folder, typically `~/Downloads/gflow-cli`), or route them to S3, MinIO, or Google Cloud Storage with [`GFLOW_CLI_STORAGE_URI`](docs/EXTERNAL_STORAGE.md).

To save one result at an exact path, pass `--out-file PATH` (for example `gflow image t2i "..." --out-file hero.png`). Use `-o/--output` to select the output format (`json|table|id`). Non-format arguments to `-o` fail fast with exit 2 reminding you to use `--out-file`. See [USAGE](docs/USAGE.md#gflow-image-t2i).

Scripts that branch on exit codes can opt in to the stable core now (`0` ok, `1` error, `2` usage, `3` auth, `130` interrupted) by setting `GFLOW_CLI_EXIT_CODES=2`. See [ERRORS: the stable core](docs/ERRORS.md#exit-codes-the-stable-core-opt-in-in-this-release).

For the full 10-minute walkthrough with troubleshooting, proxy/mirror config, and multi-account setup, see **[USER_GUIDE: Journey 1](docs/USER_GUIDE.md#journey-1--first-time-setup-10-minutes)**.

## Which Google Flow models does gflow-cli support?

`gflow models list` prints the full list from the installed version (including `veo-lite-lp`, a lower-priority Veo 3.1 Lite), with no call to Flow. Its `retires on` column shows the models Flow has said it will retire.

| Kind | Model | Alias | Max length / refs |
|---|---|---|---|
| Video | Omni 1.2 Flash | `omni-1.2` | 15 s, 7 reference images |
| Video | Omni Flash (1.1) | `omni-flash` | 10 s, 7 reference images; Flow retires it on 2026-12-05 |
| Video | Veo 3.1 Quality | `veo-quality` | 8 s; Flow retires it on 2026-12-05 |
| Video | Veo 3.1 Fast | `veo-fast` | 8 s, 3 reference images; Flow retires it on 2026-12-05 |
| Video | Veo 3.1 Lite | `veo-lite` | 8 s, 3 reference images |
| Image | Nano Banana 2.1 | `nano2` | 10 reference images |
| Image | Nano Banana Pro | `nano-pro` | 10 reference images |
| Image | Nano Banana 2 Lite | `nano2-lite` | 3 reference images |
| Image | Imagen 4 (not in Flow's own menu) | `imagen4` | 3 reference images |

For the three models Flow retires on 2026-12-05, use `veo-lite` or `omni-1.2` instead ([known issue](KNOWN_ISSUES.md#flow-retires-omni-11-flash-veo-31-fast-and-veo-31-quality-on-2026-12-05)).

Video comes in 16:9 and 9:16; images in 16:9, 4:3, 1:1, 3:4 and 9:16. Which models and durations your account sees depends on your Flow plan; `gflow capabilities` reports what this install can drive.

## How does gflow-cli protect my Flow credits and my account?

- **Only video spends credits.** Image generation spends no credits (it counts against a daily image quota), and Scene stitching is free.
- **A server that cannot spend.** `gflow mcp run --no-spend` never registers the credit-spending tools, so an agent cannot call them at all.
- **Cost before commitment on multi-clip runs.** `video chain`, `video extend` and `movie run` take `--dry-run` to show the plan without submitting anything, and `chain` and `extend` ask before they spend.
- **Never billed twice.** A billed request is sent once and never retried automatically, and `gflow run --resume` regenerates only the rows the local catalog does not already hold.
- **Every error says whether you were charged.** Errors carry `charged: yes | no | maybe` and a `next_action` (`retry`, `reauth`, `reconcile`) in both the CLI's `--json` output and MCP replies ([ERRORS](docs/ERRORS.md)).
- **Paced like a person.** gflow uses your real Ego or Chrome browser with randomised interaction timing and paced submissions. It does no IP rotation, uses no proxy unless you set one, and does no fingerprint spoofing by default ([ACCOUNT_SAFETY](docs/ACCOUNT_SAFETY.md)).
- **Fails loudly.** When Flow's interface changes, the run stops with a distinct exit code (selector drift is exit 23) instead of guessing.

## How does gflow-cli compare with other Google Flow automation tools?

Compared from each project's own README on 2026-11-25. "—" means that README does not state it.

| | gflow-cli (this fork) | [GTAI-1/flow-mcp](https://github.com/GTAI-1/flow-mcp) | [ByteLandTechnology/flow-mcp](https://github.com/ByteLandTechnology/flow-mcp) | [kodelyx/flow-agent](https://github.com/kodelyx/flow-agent) | [swissmarley/gflow-cli](https://github.com/swissmarley/gflow-cli) | [crisng95/flowkit](https://github.com/crisng95/flowkit) |
|---|---|---|---|---|---|---|
| Surfaces | CLI and MCP server (29 tools), parity enforced in CI | MCP server, local web panel | MCP server | CLI, MCP server (5 tools), OpenAI-compatible REST API | CLI | Chrome extension, local REST API, dashboards |
| Browser runtime | **Ego (`ego lite` TaskSpace)**, system Chrome, Playwright/Patchright | — | — | Chrome extension | — | Chrome extension |
| Install | Release wheel / git (`uv tool install --with playwright==1.61.0 ...`) | git clone, npm build | npm, binaries | clone, `pip install -e`, unpacked Chrome extension, bridge process | npm | git clone, load unpacked extension |
| Official MCP Registry | Upstream (`io.github.ffroliva/gflow-cli`) | — | — | — | no MCP | no MCP |
| MCP over HTTP | Yes (`gflow serve`) | — | — | SSE (per its `docs/MCP_GUIDE.md`) | no MCP | no MCP |
| macOS / Windows / Linux | All three (Ego TaskSpace tested on macOS) | macOS, Windows | All three | — | — | macOS, Linux; Windows through WSL or Git Bash |
| Licence | MIT | — | MIT | MIT (README; no licence file in the repository) | MIT | MIT |
| Video, image, start/end frames, references | Yes | Yes | Yes | Text- and image-to-video, text-to-image | Yes | Yes |
| Extend past 8 s | Yes | Yes | Yes | — | Yes (to 148 s) | — |
| Characters | Yes | Yes, with edit | Yes, with edit | — | Yes | Yes |
| Upscale | Video 4K/1080p/720p, image 2K/4K | 1080p, 2K | — | — | 2K, 4K | Image 2K/4K export; video upscale not ported |
| OpenAI-compatible API | Images (`POST /v1/images/generations` on `gflow serve`); video planned ([#1365](https://github.com/ffroliva/gflow-cli/issues/1365)) | — | — | Yes | — | — |
| Pool credits across Google accounts | No (one profile per call; switch with `gflow auth use`) | — | — | Yes | — | — |
| Spend lockout for agents (`--no-spend`) | Yes | — | — | — | — | — |
| `charged` field on every error | Yes | — | — | — | — | — |
| Per-call credit cap | Yes (`--max-credits`, read from Flow's own quote) | Yes (`max_credits`) | — | — | — | — |
| Video-to-video edit | Yes (`video edit`, flow.google.com; local file with up to 5 references, or a clip) | Yes | Yes | — | — | — |
| Narration audio | Yes (audio narrate: edge-tts or Gemini voices) | Yes | — | — | — | Yes |
| Captions | Yes (`video captions`, `.srt` export) | Yes | — | — | — | — |
| Join clips | Yes, server-side (`scene create`) or local with music and voiceover (`video assemble`) | Yes, with music and voiceover | — | — | Yes (scene) | Yes, with music and narration |
| Machine-readable self-description | `capabilities`, `--help --json`, `models`, `llms.txt`, agent skills | — | — | — | — | Agent skills |

## Frequently asked questions

### Why use this fork instead of upstream `gflow-cli`?

Use this fork if you want to drive Google Flow through an already-running, already-logged-in **Ego browser (`ego lite`)** via isolated `ego-browser` TaskSpaces — without installing Google Chrome, downloading Playwright Chromium, or exporting cookies — or if you want the video upscale hydration/timeout/WAF fixes right away. If you only use system Chrome / Playwright, upstream `ffroliva/gflow-cli` works identically (and this fork contributes generic bugfixes back upstream).

### Is gflow-cli an official Google tool?

No. It is an independent, MIT-licensed project that drives your own signed-in Google Flow session.

### Is this the gflow-cli package on npm or JSR?

No. Other projects use the name, including Node.js packages on npm and JSR. Upstream `gflow-cli` is the Python package on PyPI (`ffroliva/gflow-cli`); this repository (`tiqovo/gflow-cli`) is the Ego Browser Edition fork.

### Do I need a Gemini or Vertex AI API key?

No. gflow-cli uses your Google account's Flow access and Flow credits, not the pay-per-use API.

### Does it cost anything?

The tool is free. Video generation spends your Flow credits; image generation spends none but counts against a daily image quota.

### Can an AI agent spend my credits without asking?

Not when you register `gflow mcp run --no-spend`: the credit-spending tools are never registered. The Claude Code plugin also ships disabled.

### Does it run headless or on a server?

Sign-in needs a display once (or an active `ego lite` session). Standard generation drives a real Chrome window (on Linux servers under Xvfb) or an active Ego TaskSpace. A pure-HTTP transport for video is blocked by Google's reCAPTCHA (see [Architecture](#architecture--current-limitations)).

### Does it work with flow.google.com as well as labs.google?

Yes. It drives both Flow frontends and chooses the driver from the host that Flow serves for your account. On `flow.google.com` it supports text-to-video, image-to-video and reference-to-video from local files, Nano Banana image generation, a single-segment extend, image and video upscale, and characters by `@Name`.

### Which Python version?

Python 3.11 or newer. `uv tool install` handles it for you.

### Where is Google Flow available?

Google lists the supported countries and territories in [Where you can use Google Flow](https://support.google.com/flow/answer/16353544). gflow-cli adds no regional access. If your network needs a proxy or a package mirror, see [Behind a proxy or a package mirror](docs/USER_GUIDE.md#15-behind-a-proxy-or-a-package-mirror).

## Examples

One command in, real Flow output back. Left: `gflow image t2i` generating a photorealistic scene in your library. Right: a frame-to-frame transform.

![gflow-cli examples: text-to-image generation, and a before/after frame transform](https://raw.githubusercontent.com/ffroliva/gflow-cli/main/docs/assets/examples.webp)

## Demo

![gflow image t2i runs a single 9:16 prompt, streams structlog output, and writes a PNG to disk](https://raw.githubusercontent.com/ffroliva/gflow-cli/main/docs/assets/example-run.gif)

A single `gflow image t2i "..." --aspect 9:16 --model nano2` call against a logged-in Flow profile. Reproduce the recording with [`scripts/record_demo.ps1`](scripts/record_demo.ps1). More formats: **[docs/DEMOS.md](docs/DEMOS.md)**.

## Documentation

[**docs/INDEX.md**](docs/INDEX.md) is the master routing layer. Quick links:

**Usage data:** gflow stores local usage counters and, after an interactive notice (and explicit consent in the EU/EEA), uploads weekly totals without an identifier. See [the privacy notice](docs/TELEMETRY.md) and [how to turn it off](docs/TELEMETRY.md#turn-usage-uploads-off-or-on).

| Topic | Read |
|---|---|
| 🎯 **Getting started** | [User Guide](docs/USER_GUIDE.md) · [Usage](docs/USAGE.md) · [Configuration](docs/CONFIGURATION.md) |
| 🧭 **Ego Browser setup** | [Ego Engine Config](docs/CONFIGURATION.md#gflow_cli_browser_engine) · [Ego Auth Strategy](docs/AUTHENTICATION.md) |
| 💾 **Storage & catalog** | [External Storage](docs/EXTERNAL_STORAGE.md) · [Data Layer](docs/DATA_LAYER.md) |
| 🎭 **Characters** | [Characters](docs/CHARACTER.md), reusable subjects (`gflow character`) |
| 🤖 **Agentic & automation** | [Instructions](docs/INSTRUCTIONS.md) · [Movie](docs/MOVIE.md) · [Tools](docs/TOOLS.md) · [MCP server](docs/MCP.md) |
| 🔐 **Auth & sessions** | [Authentication](docs/AUTHENTICATION.md) · [Known issues](KNOWN_ISSUES.md) |
| 🏗️ **Internals** | [Architecture](docs/ARCHITECTURE.md) · [Security](docs/SECURITY.md) · [Usage data notice](docs/TELEMETRY.md) · [Debugging](docs/DEBUGGING.md) |
| 📦 **Releases** | [Changelog](CHANGELOG.md) · [Roadmap](ROADMAP.md) · [Release protocol](RELEASE.md) · [Project status](docs/PROJECT_STATUS.md) |
| 🤝 **Contributing** | [Contributing](CONTRIBUTING.md) · [Development](docs/DEVELOPMENT.md) · [GitHub workflow](docs/GITHUB.md) |

## For AI agents & LLMs

gflow-cli ships four agent entry points. Pick the one your tool reads first.

| File | Audience | Tools |
|---|---|---|
| [**AGENTS.md**](AGENTS.md) | Universal coding-agent spec | Cursor · Codex · Aider · Antigravity · Jules · Devin · Windsurf · Zed · Warp · opencode · Copilot |
| [**CLAUDE.md**](CLAUDE.md) | Claude Code's auto-loaded memory | Claude Code |
| [**llms.txt**](llms.txt) | LLM-readable summary (llmstxt.org format) | Paste into ChatGPT, Claude, or Gemini to onboard the model |
| [`skills/gflow-cli/SKILL.md`](skills/gflow-cli/SKILL.md) | Claude Code / Agent Skill | Symlink into `~/.claude/skills/` |

An agent can also read the whole command tree from the CLI itself: `gflow --help --json`.

## Architecture & current limitations

```text
gflow CLI  →  Provider (interchangeable)  →  Flow (ui_automation) / Mock (tests)
                                              ├── GFLOW_CLI_BROWSER_ENGINE=ego
                                              │     → _ego_engine.py ↔ _ego_bridge.mjs
                                              │       ↔ ego-browser nodejs TaskSpace ↔ running ego lite
                                              └── default (playwright / patchright)
                                                    → headed Chrome / Chromium profile
                                              ↓
                              flow.google.com (batchexecute) / aisandbox-pa.googleapis.com
```

**Browser engines:**
- **`ego` (`BrowserEngine.EGO`, this fork):** drives your running `ego lite` default profile through isolated `ego-browser` TaskSpaces (`_ego_engine.py` + `_ego_bridge.mjs`), implementing Playwright-compatible `Page`, `Locator`, `Response`, and `route`/`fetch` interception over Node IPC.
- **`playwright` / `patchright` (upstream default):** drives a persistent system Chrome or Chromium profile.

**Two Flow frontends:** Google is moving accounts from `labs.google` to `flow.google.com` ([#639](https://github.com/ffroliva/gflow-cli/issues/639)), and both frontends are routed automatically based on the host your account is served.

**What's blocked:** a pure HTTP transport for video generation (video upload returns HTTP 401 outside a real browser session and requires a Flow-minted reCAPTCHA token). Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Project status

**Beta.** End-to-end capabilities on `ui_automation` (Chrome & Ego TaskSpaces):

- images: `t2i`, `i2i`, upload, upscale and batch;
- video: `t2v`, `i2v`, `r2v`, `chain`, `extend`, `edit` and `upscale`;
- `gflow movie`, `gflow instructions`, `gflow character`, `gflow scene`, and `--tool` prompt rewriting;
- MCP server (`gflow mcp run` / `gflow serve`) with CI-enforced CLI↔MCP parity.

Full history lives in [CHANGELOG.md](CHANGELOG.md).

## Upstream & Support

This repository (`tiqovo/gflow-cli`) is a community fork of [**`ffroliva/gflow-cli`**](https://github.com/ffroliva/gflow-cli).

- **Fork bugs & Ego issues**: open an issue on [tiqovo/gflow-cli/issues](https://github.com/tiqovo/gflow-cli/issues).
- **Upstream support**: `gflow-cli` itself is created and maintained by Flavio Oliva (`ffroliva`), who verifies upstream releases against real Google Flow using real AI credits. You can sponsor upstream development below:

[![Sponsor $5 one-time](https://img.shields.io/badge/☕_sponsor_upstream-$5_one--time-ea4aaa?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/ffroliva/sponsorships?frequency=one-time&amount=5)
[![Sponsor $5 a month](https://img.shields.io/badge/💖_sponsor_upstream-$5_a_month-ea4aaa?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/ffroliva/sponsorships?frequency=monthly&amount=5)

<!-- sponsors:start -->
No sponsors yet. <a href="https://github.com/sponsors/ffroliva/sponsorships?frequency=one-time&amp;amount=5">Sponsor upstream ffroliva/gflow-cli</a>.
<!-- sponsors:end -->

## License & legal

[MIT License](LICENSE) © 2026 Flavio Oliva (`ffroliva`) and fork contributors. The MIT license covers `gflow-cli`'s code only. It grants no rights to Flow, Veo model output, or any Google service. Google's own terms govern your generations. See [DISCLAIMER](DISCLAIMER.md).

## Acknowledgements

- [`ffroliva/gflow-cli`](https://github.com/ffroliva/gflow-cli), the upstream project this fork builds upon.
- [`edge-tts`](https://github.com/rany2/edge-tts), design inspiration for community SDKs over private cloud APIs.
- [`googleapis/python-genai`](https://github.com/googleapis/python-genai), the official Veo SDK.
- [Keysight, *Google Labs – Flow AI with Veo3: A Network Traffic Analysis*](https://www.keysight.com/blogs/en/tech/nwvs/2025/08/04/google-flow-ai-har-analysis), an independent capture that helped validate the route patterns.

---

## Stats

[![GitHub stars](https://img.shields.io/github/stars/tiqovo/gflow-cli?style=social&cacheSeconds=3600)](https://github.com/tiqovo/gflow-cli/stargazers)
[![GitHub forks](https://img.shields.io/github/forks/tiqovo/gflow-cli?style=social&cacheSeconds=3600)](https://github.com/tiqovo/gflow-cli/network/members)
[![GitHub issues](https://img.shields.io/github/issues/tiqovo/gflow-cli?cacheSeconds=3600)](https://github.com/tiqovo/gflow-cli/issues)
[![GitHub releases](https://img.shields.io/github/v/release/tiqovo/gflow-cli?include_prereleases&cacheSeconds=3600)](https://github.com/tiqovo/gflow-cli/releases)
[![GitHub last commit](https://img.shields.io/github/last-commit/tiqovo/gflow-cli/develop?cacheSeconds=3600)](https://github.com/tiqovo/gflow-cli/commits/develop)
[![Type checked: pyright](https://img.shields.io/badge/type%20checked-pyright-blue.svg)](https://github.com/microsoft/pyright)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)
[![Platforms: macOS · Windows · Linux](https://img.shields.io/badge/platforms-macOS%20%C2%B7%20Windows%20%C2%B7%20Linux-lightgrey.svg)](docs/CONFIGURATION.md)

If this Ego Browser Edition fork saves you time, please ⭐ [tiqovo/gflow-cli](https://github.com/tiqovo/gflow-cli) and upstream [ffroliva/gflow-cli](https://github.com/ffroliva/gflow-cli).
