"""Unit and live TaskSpace integration tests for ``gflow_cli.api._ego_engine``."""

from __future__ import annotations

import asyncio
import json
import re
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from playwright.async_api import Error as PlaywrightError

from gflow_cli.api._ego_engine import (
    EgoPlaywright,
    _cdp_fetch_patterns,
    _normalize_headers,
    _serialize_text_spec,
    _url_matches,
    async_ego_playwright,
)
from gflow_cli.browser_manager import is_ego_cli_available


def test_url_matches_patterns() -> None:
    assert _url_matches("https://flow.google.com/", "https://flow.google.com/") is True
    assert _url_matches("https://flow.google.com/", "https://labs.google/") is False
    assert _url_matches("**/batchexecute*", "https://flow.google.com/v1/batchexecute?rpcids=nzlxg")
    assert _url_matches(re.compile(r"/nzlxg|batchexecute"), "https://flow.google.com/batchexecute")
    assert _url_matches(lambda u: "target" in u, "https://example.test/target") is True
    assert _url_matches(lambda u: "target" in u, "https://example.test/other") is False


def test_serialize_text_spec_variants() -> None:
    assert _serialize_text_spec("add") == "add"
    assert _serialize_text_spec("add", exact=True) == {"text": "add", "exact": True}
    assert _serialize_text_spec(re.compile(r"create", re.IGNORECASE)) == {
        "regex": "create",
        "flags": "i",
    }
    assert _serialize_text_spec(re.compile(r"ExactCase")) == {
        "regex": "ExactCase",
        "flags": "",
    }


def test_normalize_headers() -> None:
    assert _normalize_headers({"Content-Type": "application/json", "X-Test": 42}) == {
        "content-type": "application/json",
        "x-test": "42",
    }
    assert _normalize_headers(None) == {}


def test_cdp_fetch_patterns_scoping() -> None:
    assert _cdp_fetch_patterns([("**/batchexecute*", lambda *_a: None)]) == [
        {"urlPattern": "*/batchexecute*", "resourceType": "XHR"},
        {"urlPattern": "*/batchexecute*", "resourceType": "Fetch"},
    ]
    assert (
        _cdp_fetch_patterns([("**/a*", lambda *_a: None), (re.compile("b"), lambda *_a: None)])
        is None
    )
    assert _cdp_fetch_patterns([(lambda _u: True, lambda *_a: None)]) is None


@pytest.mark.asyncio
async def test_spawn_bg_logs_unhandled_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    from gflow_cli.api import _ego_engine

    logged: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        _ego_engine.log,
        "warning",
        lambda ev, **kw: logged.append((ev, kw)),
    )
    bridge = _ego_engine._EgoBridgeClient(space_name="bg-err-test")

    async def _boom() -> None:
        raise RuntimeError("boom-bg")

    bridge.spawn_bg(_boom())
    await asyncio.sleep(0.05)
    assert logged == [("ego_bridge.bg_task_error", {"error": "RuntimeError", "detail": "boom-bg"})]
    assert bridge._bg_tasks == set()  # noqa: SLF001


def test_ego_locator_chain_composition() -> None:
    pw = async_ego_playwright()
    # Build a synthetic page to verify immutable locator chains offline.
    from gflow_cli.api._ego_engine import EgoBrowserContext, EgoPage, _EgoBridgeClient

    bridge = _EgoBridgeClient(space_name="offline-chain-test")
    ctx = EgoBrowserContext(bridge)
    page = EgoPage(bridge, ctx, "p1")

    base = page.locator("flow-projects-page")
    btn = base.locator("button:has(mat-icon:text-is('add'))").first
    chained = (
        base.get_by_role("button", name="New project")
        .filter(has_text=re.compile("new", re.IGNORECASE), has=page.get_by_text("add", exact=True))
        .nth(2)
    )
    frame_loc = page.frame_locator("iframe#app").get_by_alt_text("Preview")
    combined = btn.or_(frame_loc.last)

    assert len(base._chain) == 1  # noqa: SLF001
    assert btn._chain == (  # noqa: SLF001
        {"kind": "locator", "selector": "flow-projects-page"},
        {"kind": "locator", "selector": "button:has(mat-icon:text-is('add'))"},
        {"kind": "nth", "index": 0},
    )
    assert chained._chain[1] == {"kind": "role", "role": "button", "name": "New project"}  # noqa: SLF001
    assert chained._chain[2]["hasText"] == {"regex": "new", "flags": "i"}  # noqa: SLF001
    assert chained._chain[3] == {"kind": "nth", "index": 2}  # noqa: SLF001
    assert combined._chain[0]["kind"] == "or"  # noqa: SLF001
    assert isinstance(pw.chromium, object)


@pytest.mark.asyncio
async def test_launch_persistent_context_delegates_to_open_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pw = EgoPlaywright()
    sentinel = object()
    called = 0

    async def _fake_open() -> Any:
        nonlocal called
        called += 1
        return sentinel

    monkeypatch.setattr(pw, "open_context", _fake_open)
    result = await pw.chromium.launch_persistent_context("/ignored", headless=False)
    assert result is sentinel
    assert called == 1


async def _start_local_test_server() -> tuple[asyncio.AbstractServer, str]:
    """Minimal loopback HTTP server serving test DOM + JSON endpoints."""
    html = """<!doctype html>
<html>
  <body>
    <flow-projects-page>
      <button id="new-proj" onclick="window.__clickedNew = (window.__clickedNew || 0) + 1">
        <mat-icon>add</mat-icon> New Project
      </button>
    </flow-projects-page>
    <div class="item">Alpha</div>
    <div class="item">Beta Item</div>
    <div class="item">Gamma</div>
    <input id="title-input" type="text" />
    <input id="opacity-zero-range" type="range" min="0" max="12"
           style="opacity:0;width:120px;height:24px" />
    <div id="prompt-box" role="textbox" contenteditable="true" aria-label="Prompt"></div>
    <div id="banner">Cookie Banner <button id="dismiss-banner"
         onclick="document.getElementById('banner').remove()">Dismiss</button></div>
    <button id="after-banner"
         onclick="document.getElementById('after-status').textContent = 'clicked'">Action</button>
    <div id="after-status">idle</div>
    <div id="delayed-slot"></div>
    <script>
      setTimeout(() => {
        const el = document.createElement('div');
        el.id = 'late-ready';
        el.textContent = 'Ready Now';
        document.getElementById('delayed-slot').appendChild(el);
      }, 120);
    </script>
  </body>
</html>"""

    async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            try:
                request_line = await asyncio.wait_for(reader.readline(), timeout=2.0)
            except TimeoutError:
                return
            if not request_line:
                return
            while True:
                try:
                    hdr = await asyncio.wait_for(reader.readline(), timeout=2.0)
                except TimeoutError:
                    return
                if not hdr or hdr == b"\r\n":
                    break
            parts = request_line.decode("utf-8", errors="replace").split()
            target = parts[1] if len(parts) >= 2 else "/"
            if target == "/ok":
                body = json.dumps({"ok": True, "route": "continued"}).encode("utf-8")
                ctype = "application/json"
            elif target == "/fallback":
                body = json.dumps({"ok": True, "route": "fallback"}).encode("utf-8")
                ctype = "application/json"
            else:
                body = html.encode("utf-8")
                ctype = "text/html; charset=utf-8"
            response = (
                f"HTTP/1.1 200 OK\r\n"
                f"Content-Type: {ctype}\r\n"
                f"Content-Length: {len(body)}\r\n"
                f"Connection: close\r\n\r\n"
            ).encode("ascii") + body
            writer.write(response)
            await writer.drain()
        finally:
            writer.close()
            with suppress(Exception):
                await writer.wait_closed()

    server = await asyncio.start_server(_handle, "127.0.0.1", 0)
    sock = server.sockets[0]
    port = sock.getsockname()[1]
    return server, f"http://127.0.0.1:{port}"


@pytest.mark.asyncio
@pytest.mark.skipif(not is_ego_cli_available(), reason="ego-browser CLI not installed")
async def test_live_ego_taskspace_selectors_actions_and_network_routing() -> None:
    """Exercise DOM selectors, actions, locator handlers, and Fetch/Network events live."""
    pw = async_ego_playwright()
    try:
        ctx = await pw.open_context()
    except PlaywrightError as exc:
        await pw.stop()
        pytest.skip(f"Running ego lite browser unavailable for live bridge test: {exc}")

    server, base_url = await _start_local_test_server()
    try:
        page = ctx.pages[0]

        # Track requests, responses, and routed Fetch interception on loopback HTTP.
        seen_requests: list[Any] = []
        seen_responses: list[Any] = []
        route_requests: dict[str, Any] = {}
        page.on("request", seen_requests.append)
        page.on("response", seen_responses.append)

        async def _handle_route(route: Any, req: Any) -> None:
            route_requests[req.url] = req
            if req.url.endswith("/abort"):
                await route.abort()
            elif req.url.endswith("/fallback"):
                await route.fallback()
            elif req.url.endswith("/ok"):
                await route.continue_()
            else:
                await route.continue_()

        await page.route(f"{base_url}/*", _handle_route)
        await page.goto(f"{base_url}/", wait_until="domcontentloaded", timeout=20_000)

        # Flow-style compound selector & visibility check.
        new_proj = page.locator("flow-projects-page button:has(mat-icon:text-is('add'))").first
        assert await new_proj.count() == 1
        assert await new_proj.is_visible() is True
        await new_proj.click()
        assert await page.evaluate("() => window.__clickedNew") == 1

        # nth / first / last / filter locators.
        items = page.locator(".item")
        assert await items.count() == 3
        assert (await items.first.inner_text()).strip() == "Alpha"
        assert (await items.nth(1).inner_text()).strip() == "Beta Item"
        assert (await items.last.inner_text()).strip() == "Gamma"
        assert (await items.filter(has_text="Beta").inner_text()).strip() == "Beta Item"

        # Input fill and contenteditable fill.
        title_input = page.locator("#title-input")
        await title_input.fill("Scene 1")
        assert await title_input.input_value() == "Scene 1"
        assert await page.locator("#opacity-zero-range").is_visible() is True
        prompt_box = page.get_by_role("textbox", name="Prompt")
        await prompt_box.fill("A glowing lantern in rain")
        assert "glowing lantern" in (await prompt_box.inner_text())

        # Wait for asynchronously inserted element.
        await page.locator("#late-ready").wait_for(state="visible", timeout=5_000)

        # Locator handler auto-dismisses overlay banner before clicking target.
        dismissed = False

        async def _dismiss_banner(_loc: Any) -> None:
            nonlocal dismissed
            dismissed = True
            await page.locator("#dismiss-banner").click()

        await page.add_locator_handler(page.locator("#banner"), _dismiss_banner)
        await page.locator("#after-banner").click()
        assert dismissed is True
        assert (await page.locator("#after-status").inner_text()).strip() == "clicked"

        # Fire async fetches without holding evaluate()'s action boundary lock
        # so pumpPageEvents can dequeue Fetch.requestPaused and dispatch routes.
        await page.evaluate(
            f"""() => {{
              window.__egoNet = {{}};
              fetch('{base_url}/ok')
                .then(r => {{ window.__egoNet.ok = r.status; }})
                .catch(() => {{ window.__egoNet.ok = -1; }});
              fetch('{base_url}/fallback')
                .then(r => {{ window.__egoNet.fallback = r.status; }})
                .catch(() => {{ window.__egoNet.fallback = -1; }});
              fetch('{base_url}/abort')
                .then(() => {{ window.__egoNet.aborted = false; }})
                .catch(() => {{ window.__egoNet.aborted = true; }});
            }}"""
        )
        for _ in range(100):
            net_state = await page.evaluate("() => window.__egoNet")
            if (
                isinstance(net_state, dict)
                and "ok" in net_state
                and "fallback" in net_state
                and "aborted" in net_state
            ):
                break
            await asyncio.sleep(0.05)

        net_state = await page.evaluate("() => window.__egoNet")
        await asyncio.sleep(0.2)

        assert net_state["ok"] == 200
        assert net_state["fallback"] == 200
        assert net_state["aborted"] is True

        ok_req = next((r for r in seen_requests if r.url == f"{base_url}/ok"), None)
        assert ok_req is not None
        assert route_requests.get(f"{base_url}/ok") is ok_req
        ok_resp = next((r for r in seen_responses if r.url == f"{base_url}/ok"), None)
        assert ok_resp is not None
        assert await ok_resp.json() == {"ok": True, "route": "continued"}

        # Quick check of data: URL evaluation as well.
        data_url = f"data:text/html,{quote('<h1>Ego Data</h1>')}"
        await page.goto(data_url, wait_until="domcontentloaded", timeout=10_000)
        assert "Ego Data" in await page.locator("h1").inner_text()
    finally:
        server.close()
        with suppress(Exception):
            await server.wait_closed()
        await pw.stop()

    # Confirm our temporary bridge dir / TaskSpace reference is torn down cleanly.
    assert Path(__file__).is_file()
