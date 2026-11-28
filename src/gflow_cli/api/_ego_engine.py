"""Playwright-compatible async engine backed by `ego-browser nodejs` TaskSpaces."""

from __future__ import annotations

# This module wraps one IPC bridge with cooperative internal classes.
# pyright: reportPrivateUsage=false
import asyncio
import base64
import contextlib
import fnmatch
import json
import os
import re
import secrets
import tempfile
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import structlog
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from gflow_cli.browser_manager import resolved_ego_cli

if TYPE_CHECKING:
    from collections.abc import Callable

log = structlog.get_logger(__name__)

_BRIDGE_PATH = Path(__file__).with_name("_ego_bridge.mjs")
_UNSET = object()


def _normalize_headers(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    mapping = cast("dict[Any, Any]", raw)
    return {str(k).lower(): str(v) for k, v in mapping.items()}


def _url_matches(matcher: Any, url: str) -> bool:
    if callable(matcher):
        return bool(matcher(url))
    if isinstance(matcher, re.Pattern):
        pattern_re = cast("re.Pattern[str]", matcher)
        return pattern_re.search(url) is not None
    pattern = str(matcher)
    if "*" in pattern or "?" in pattern:
        regex = fnmatch.translate(pattern.replace("**", "*"))
        return re.match(regex, url) is not None
    return url == pattern


def _serialize_text_spec(spec: Any, *, exact: bool = False) -> Any:
    if isinstance(spec, re.Pattern):
        pattern_re = cast("re.Pattern[str]", spec)
        flags = "i" if (pattern_re.flags & re.IGNORECASE) else ""
        return {"regex": pattern_re.pattern, "flags": flags}
    if exact:
        return {"text": str(spec), "exact": True}
    return str(spec)


def _cdp_fetch_patterns(
    handlers: list[tuple[Any, Callable[..., Any]]],
) -> list[dict[str, str]] | None:
    """Convert Playwright string glob route patterns into scoped CDP Fetch patterns.

    Returns ``None`` (broad ``*`` fallback) when any handler uses a callable or regex.
    """
    globs: list[str] = []
    for pat, _ in handlers:
        if not isinstance(pat, str) or not pat:
            return None
        cdp_pat = pat.replace("**", "*")
        if cdp_pat not in globs:
            globs.append(cdp_pat)
    if not globs:
        return None
    return [{"urlPattern": g, "resourceType": rt} for g in globs for rt in ("XHR", "Fetch")]


class _EgoBridgeClient:
    """Persistent Unix-socket NDJSON-RPC connection to `ego-browser nodejs`."""

    def __init__(self, space_name: str | None = None) -> None:
        self._space_name = space_name or f"gflow-{os.getpid()}-{secrets.token_hex(3)}"
        self._tmp_dir: tempfile.TemporaryDirectory[str] | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._server: asyncio.AbstractServer | None = None
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._read_task: asyncio.Task[None] | None = None
        self._drain_tasks: list[asyncio.Task[None]] = []
        self._stderr_tail: deque[str] = deque(maxlen=40)
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._next_id = 1
        self._pages: dict[str, EgoPage] = {}
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._closed = False

    @property
    def tmp_dir_path(self) -> str:
        assert self._tmp_dir is not None
        return self._tmp_dir.name

    def register_page(self, page: EgoPage) -> None:
        self._pages[page._page_id] = page  # noqa: SLF001

    def _on_bg_done(self, task: asyncio.Task[Any]) -> None:
        self._bg_tasks.discard(task)
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                log.warning(
                    "ego_bridge.bg_task_error",
                    error=type(exc).__name__,
                    detail=str(exc)[:200],
                )

    def spawn_bg(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._on_bg_done)

    async def _drain_pipe(self, stream: asyncio.StreamReader | None, record: bool) -> None:
        if stream is None:
            return
        with contextlib.suppress(Exception):
            while True:
                raw = await stream.readline()
                if not raw:
                    break
                if record:
                    line = raw.decode("utf-8", errors="replace").rstrip()
                    if line:
                        self._stderr_tail.append(line[:300])

    async def start(self) -> dict[str, Any]:
        ego_cli = resolved_ego_cli()
        if not ego_cli:
            msg = "ego-browser CLI not found on system."
            raise PlaywrightError(msg)

        self._tmp_dir = tempfile.TemporaryDirectory(prefix="gflow-ego-bridge-")
        os.chmod(self._tmp_dir.name, 0o700)
        sock_path = os.path.join(self._tmp_dir.name, "bridge.sock")

        connected = asyncio.get_running_loop().create_future()

        async def _on_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            self._reader = reader
            self._writer = writer
            if not connected.done():
                connected.set_result(True)

        self._server = await asyncio.start_unix_server(
            _on_client, path=sock_path, limit=16 * 1024 * 1024
        )
        os.chmod(sock_path, 0o600)

        bridge_body = _BRIDGE_PATH.read_text(encoding="utf-8")
        bootstrap = (
            f"const __BRIDGE_SOCK = {json.dumps(sock_path)};\n"
            f"const __BRIDGE_SPACE = {json.dumps(self._space_name)};\n"
            f"{bridge_body}"
        )

        self._proc = await asyncio.create_subprocess_exec(
            ego_cli,
            "nodejs",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert self._proc.stdin is not None
        self._proc.stdin.write(bootstrap.encode("utf-8"))
        await self._proc.stdin.drain()
        self._proc.stdin.close()

        self._drain_tasks = [
            asyncio.create_task(self._drain_pipe(self._proc.stdout, False)),
            asyncio.create_task(self._drain_pipe(self._proc.stderr, True)),
        ]
        try:
            await asyncio.wait_for(connected, timeout=20.0)
        except Exception as exc:
            stderr_txt = ""
            if self._proc.returncode is not None and self._proc.stderr is not None:
                stderr_txt = (await self._proc.stderr.read()).decode("utf-8", errors="replace")
            await self.close()
            msg = f"Failed to connect to ego-browser nodejs bridge: {stderr_txt or exc}"
            raise PlaywrightError(msg) from exc

        self._read_task = asyncio.create_task(self._read_loop())
        return await self.call("init", {}, timeout=30.0)

    def _handle_rpc_message(self, msg: dict[str, Any]) -> None:
        if "id" in msg:
            fut = self._pending.pop(int(msg["id"]), None)
            if fut is None or fut.done():
                return
            if msg.get("ok"):
                fut.set_result(msg.get("result"))
            else:
                err_msg = str(msg.get("error") or "ego-browser bridge error")
                err_cls = (
                    PlaywrightTimeoutError
                    if msg.get("errorType") == "TimeoutError"
                    else PlaywrightError
                )
                fut.set_exception(err_cls(err_msg))
        elif "event" in msg:
            self._dispatch_event(msg)

    def _fail_pending(self) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(PlaywrightError("ego-browser bridge disconnected"))
        self._pending.clear()

    async def _read_loop(self) -> None:
        assert self._reader is not None
        try:
            while not self._closed:
                raw = await self._reader.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                with contextlib.suppress(json.JSONDecodeError):
                    self._handle_rpc_message(json.loads(line))
        except Exception as exc:  # noqa: BLE001
            log.debug("ego_bridge.read_loop_error", error=type(exc).__name__)
        finally:
            if not self._closed:
                self._closed = True
                log.warning(
                    "ego_bridge.read_loop_ended",
                    returncode=self._proc.returncode if self._proc else None,
                    stderr_tail=list(self._stderr_tail)[-10:],
                )
            self._fail_pending()

    def _dispatch_event(self, msg: dict[str, Any]) -> None:
        page_id = str(msg.get("pageId") or "")
        page = self._pages.get(page_id)
        if page is not None:
            page._handle_bridge_event(msg)  # noqa: SLF001

    async def call(self, op: str, params: dict[str, Any], *, timeout: float = 60.0) -> Any:
        if self._closed or self._writer is None:
            msg = "ego-browser bridge is closed"
            raise PlaywrightError(msg)
        req_id = self._next_id
        self._next_id += 1
        fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        payload = json.dumps({"id": req_id, "op": op, "params": params}) + "\n"
        try:
            self._writer.write(payload.encode("utf-8"))
            await self._writer.drain()
            return await asyncio.wait_for(fut, timeout=timeout)
        except TimeoutError as exc:
            self._pending.pop(req_id, None)
            msg = f"Timeout {int(timeout * 1000)}ms waiting for ego-browser op {op}"
            raise PlaywrightTimeoutError(msg) from exc
        except Exception:
            self._pending.pop(req_id, None)
            raise

    async def _send_close_op(self) -> None:
        with contextlib.suppress(Exception):
            if self._writer is None or self._writer.is_closing():
                return
            req_id = self._next_id
            self._next_id += 1
            fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
            self._pending[req_id] = fut
            payload = (json.dumps({"id": req_id, "op": "close", "params": {}}) + "\n").encode()
            self._writer.write(payload)
            await self._writer.drain()
            await asyncio.wait_for(fut, timeout=10.0)

    async def _close_transport(self) -> None:
        if self._writer is not None:
            self._writer.close()
            with contextlib.suppress(Exception):
                await self._writer.wait_closed()
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(Exception):
                await self._server.wait_closed()

    async def _stop_subprocess(self) -> None:
        if self._proc is None or self._proc.returncode is not None:
            return
        self._proc.terminate()
        try:
            await asyncio.wait_for(self._proc.wait(), timeout=4.0)
        except (TimeoutError, asyncio.CancelledError):
            self._proc.kill()
            with contextlib.suppress(BaseException):
                await self._proc.wait()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._send_close_op()
        for task in list(self._bg_tasks):
            task.cancel()
        self._bg_tasks.clear()
        for task in self._drain_tasks:
            task.cancel()
        self._drain_tasks.clear()
        if self._read_task is not None:
            self._read_task.cancel()
            with contextlib.suppress(BaseException):
                await self._read_task
        await self._close_transport()
        await self._stop_subprocess()
        if self._tmp_dir is not None:
            with contextlib.suppress(Exception):
                self._tmp_dir.cleanup()
            self._tmp_dir = None


class EgoRequest:
    """Playwright Request-compatible object."""

    def __init__(
        self,
        *,
        url: str,
        method: str = "GET",
        post_data: str | None = None,
        headers: dict[str, str] | None = None,
        resource_type: str = "",
    ) -> None:
        self.url = url
        self.method = method
        self.post_data = post_data
        self.headers = headers or {}
        self.resource_type = resource_type


class EgoResponse:
    """Playwright Response-compatible object reading body lazily via CDP."""

    def __init__(
        self,
        *,
        bridge: _EgoBridgeClient,
        page_id: str,
        request_id: str,
        url: str,
        status: int,
        status_text: str,
        headers: dict[str, str],
        request: EgoRequest | None = None,
    ) -> None:
        self._bridge = bridge
        self._page_id = page_id
        self._request_id = request_id
        self.url = url
        self.status = status
        self.status_text = status_text
        self.ok = 200 <= status < 300
        self.headers = {str(k).lower(): str(v) for k, v in headers.items()}
        self.request = request
        self._body_bytes: bytes | None = None

    async def body(self) -> bytes:
        if self._body_bytes is not None:
            return self._body_bytes
        res = await self._bridge.call(
            "get_response_body",
            {"pageId": self._page_id, "requestId": self._request_id},
            timeout=15.0,
        )
        raw = str(res.get("body") or "")
        if res.get("base64Encoded"):
            self._body_bytes = base64.b64decode(raw)
        else:
            self._body_bytes = raw.encode("utf-8")
        return self._body_bytes

    async def text(self) -> str:
        return (await self.body()).decode("utf-8", errors="replace")

    async def json(self) -> Any:
        return json.loads(await self.text())


class EgoRoute:
    """Playwright Route-compatible interception handle."""

    def __init__(
        self,
        *,
        bridge: _EgoBridgeClient,
        page_id: str,
        fetch_request_id: str,
        request: EgoRequest,
    ) -> None:
        self._bridge = bridge
        self._page_id = page_id
        self._fetch_request_id = fetch_request_id
        self.request = request
        self.handled = False
        self.fell_back = False

    async def continue_(
        self,
        *,
        post_data: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        if self.handled:
            return
        self.handled = True
        self.fell_back = False
        params: dict[str, Any] = {
            "pageId": self._page_id,
            "fetchRequestId": self._fetch_request_id,
        }
        if post_data is not None:
            params["postData"] = post_data
        if headers is not None:
            params["headers"] = headers
        await self._bridge.call("fetch_continue", params, timeout=10.0)

    async def abort(self, error_code: str = "aborted") -> None:
        if self.handled:
            return
        self.handled = True
        self.fell_back = False
        await self._bridge.call(
            "fetch_fail",
            {
                "pageId": self._page_id,
                "fetchRequestId": self._fetch_request_id,
                "errorReason": "Aborted",
            },
            timeout=10.0,
        )

    async def fallback(self, **_kwargs: Any) -> None:
        self.fell_back = True


class EgoAPIResponse:
    """Playwright APIResponse-compatible object."""

    def __init__(
        self,
        *,
        status: int,
        status_text: str,
        url: str,
        headers: dict[str, str],
        body_bytes: bytes,
    ) -> None:
        self.status = status
        self.status_text = status_text
        self.ok = 200 <= status < 300
        self.url = url
        self.headers = headers
        self._body_bytes = body_bytes

    async def body(self) -> bytes:
        return self._body_bytes

    async def text(self) -> str:
        return self._body_bytes.decode("utf-8", errors="replace")

    async def json(self) -> Any:
        return json.loads(await self.text())

    async def dispose(self) -> None:
        return None


class EgoAPIRequestContext:
    """Playwright APIRequestContext-compatible wrapper over Page/Node fetch."""

    def __init__(self, bridge: _EgoBridgeClient, page_id_fn: Callable[[], str]) -> None:
        self._bridge = bridge
        self._page_id_fn = page_id_fn

    async def _send(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        data: Any = None,
        timeout: float | None = None,
        max_redirects: int | None = None,
        **_extra: Any,
    ) -> EgoAPIResponse:
        body: str | None = None
        if data is not None:
            body = data if isinstance(data, str) else json.dumps(data)
        to_ms = int(timeout) if timeout is not None else 30_000
        params: dict[str, Any] = {
            "pageId": self._page_id_fn(),
            "url": url,
            "method": method,
            "headers": headers or {},
            "body": body,
            "timeout": to_ms,
            "tmpDir": self._bridge.tmp_dir_path,
        }
        if max_redirects is not None:
            params["maxRedirects"] = max_redirects
        res = await self._bridge.call(
            "request_fetch",
            params,
            timeout=max(30.0, (to_ms / 1000.0) + 10.0),
        )
        raw = base64.b64decode(res.get("bodyBase64") or "")
        return EgoAPIResponse(
            status=int(res.get("status") or 0),
            status_text=str(res.get("statusText") or ""),
            url=str(res.get("url") or url),
            headers=_normalize_headers(res.get("headers")),
            body_bytes=raw,
        )

    async def get(self, url: str, **kwargs: Any) -> EgoAPIResponse:
        return await self._send("GET", url, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> EgoAPIResponse:
        return await self._send("POST", url, **kwargs)

    async def patch(self, url: str, **kwargs: Any) -> EgoAPIResponse:
        return await self._send("PATCH", url, **kwargs)


class EgoKeyboard:
    """Playwright Keyboard-compatible wrapper."""

    def __init__(self, bridge: _EgoBridgeClient, page_id: str) -> None:
        self._bridge = bridge
        self._page_id = page_id

    async def press(self, key: str, *, delay: int | None = None) -> None:
        await self._bridge.call(
            "keyboard",
            {"pageId": self._page_id, "action": "press", "key": key, "delay": delay},
        )

    async def type(self, text: str, *, delay: int | None = None) -> None:
        await self._bridge.call(
            "keyboard",
            {"pageId": self._page_id, "action": "type", "text": text, "delay": delay},
        )

    async def insert_text(self, text: str) -> None:
        await self._bridge.call(
            "keyboard",
            {"pageId": self._page_id, "action": "insert_text", "text": text},
        )

    async def down(self, key: str) -> None:
        await self._bridge.call(
            "keyboard",
            {"pageId": self._page_id, "action": "down", "key": key},
        )

    async def up(self, key: str) -> None:
        await self._bridge.call(
            "keyboard",
            {"pageId": self._page_id, "action": "up", "key": key},
        )


class EgoMouse:
    """Playwright Mouse-compatible wrapper."""

    def __init__(self, bridge: _EgoBridgeClient, page_id: str) -> None:
        self._bridge = bridge
        self._page_id = page_id

    async def click(self, x: float, y: float, **options: Any) -> None:
        await self._bridge.call(
            "mouse",
            {"pageId": self._page_id, "action": "click", "x": x, "y": y, "options": options},
        )

    async def move(self, x: float, y: float, **options: Any) -> None:
        await self._bridge.call(
            "mouse",
            {"pageId": self._page_id, "action": "move", "x": x, "y": y, "options": options},
        )

    async def wheel(self, delta_x: float, delta_y: float, **options: Any) -> None:
        await self._bridge.call(
            "mouse",
            {
                "pageId": self._page_id,
                "action": "wheel",
                "deltaX": delta_x,
                "deltaY": delta_y,
                "options": options,
            },
        )


class EgoFileChooser:
    """Playwright FileChooser-compatible handle."""

    def __init__(self, bridge: _EgoBridgeClient, page_id: str, chooser_id: str) -> None:
        self._bridge = bridge
        self._page_id = page_id
        self._chooser_id = chooser_id

    async def set_files(self, files: str | Path | list[str | Path]) -> None:
        file_list = [str(f) for f in files] if isinstance(files, (list, tuple)) else [str(files)]
        await self._bridge.call(
            "file_chooser_set_files",
            {"pageId": self._page_id, "chooserId": self._chooser_id, "files": file_list},
            timeout=30.0,
        )


class _ExpectFileChooserCM:
    """Async context manager emulating ``page.expect_file_chooser(timeout=...)``."""

    def __init__(self, page: EgoPage, timeout_ms: int) -> None:
        self._page = page
        self._timeout_ms = timeout_ms
        self._future: asyncio.Future[EgoFileChooser] = asyncio.get_running_loop().create_future()

    @property
    def value(self) -> asyncio.Future[EgoFileChooser]:
        return self._future

    async def __aenter__(self) -> _ExpectFileChooserCM:
        self._page._armed_file_chooser = self  # noqa: SLF001
        return self

    async def __aexit__(self, exc_type: Any, _exc: Any, _tb: Any) -> None:
        if self._page._armed_file_chooser is self:  # noqa: SLF001
            self._page._armed_file_chooser = None  # noqa: SLF001
        if exc_type is None and not self._future.done():
            msg = f"Timeout {self._timeout_ms}ms waiting for file chooser"
            self._future.set_exception(PlaywrightTimeoutError(msg))


class _EgoLocatorChainMixin:
    """Locator chaining builders shared by ``EgoLocator``."""

    _page: EgoPage
    _chain: tuple[dict[str, Any], ...]

    def _extend(self, step: dict[str, Any]) -> EgoLocator:
        return EgoLocator(self._page, (*self._chain, step))

    def locator(self, selector: str) -> EgoLocator:
        return self._extend({"kind": "locator", "selector": selector})

    def get_by_role(self, role: str, *, name: str | re.Pattern[str] | None = None) -> EgoLocator:
        step: dict[str, Any] = {"kind": "role", "role": role}
        if name is not None:
            step["name"] = _serialize_text_spec(name)
        return self._extend(step)

    def get_by_text(self, text: str | re.Pattern[str], *, exact: bool = False) -> EgoLocator:
        return self._extend({"kind": "text", "text": _serialize_text_spec(text, exact=exact)})

    def get_by_alt_text(self, text: str | re.Pattern[str], *, exact: bool = False) -> EgoLocator:
        return self._extend({"kind": "alt_text", "text": _serialize_text_spec(text, exact=exact)})

    def frame_locator(self, selector: str) -> EgoLocator:
        return self._extend({"kind": "frame", "chain": [{"kind": "locator", "selector": selector}]})

    @property
    def first(self) -> EgoLocator:
        return self._extend({"kind": "nth", "index": 0})

    @property
    def last(self) -> EgoLocator:
        return self._extend({"kind": "nth", "index": -1})

    def nth(self, index: int) -> EgoLocator:
        return self._extend({"kind": "nth", "index": index})

    def filter(
        self,
        *,
        has_text: str | re.Pattern[str] | None = None,
        has: EgoLocator | None = None,
    ) -> EgoLocator:
        step: dict[str, Any] = {"kind": "filter"}
        if has_text is not None:
            step["hasText"] = _serialize_text_spec(has_text)
        if has is not None:
            step["hasChain"] = list(has._chain)  # noqa: SLF001
        return self._extend(step)

    def or_(self, other: EgoLocator) -> EgoLocator:
        return EgoLocator(
            self._page,
            ({"kind": "or", "a": list(self._chain), "b": list(other._chain)},),
        )


class _EgoLocatorQueryMixin:
    """Read/query operations shared by ``EgoLocator``."""

    _page: EgoPage
    _chain: tuple[dict[str, Any], ...]

    async def _locator_query(
        self,
        query: str,
        *,
        arg: dict[str, Any] | None = None,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "pageId": self._page._page_id,  # noqa: SLF001
            "chain": list(self._chain),
            "query": query,
        }
        if arg is not None:
            payload["arg"] = arg
        return await self._page._bridge.call("locator_query", payload, timeout=timeout)  # noqa: SLF001

    async def count(self) -> int:
        res = await self._locator_query("count")
        return int(res.get("count") or 0)

    async def _state(self) -> dict[str, bool]:
        return await self._locator_query("state")

    async def is_visible(self, **_kwargs: Any) -> bool:
        return bool((await self._state()).get("visible"))

    async def is_enabled(self, **_kwargs: Any) -> bool:
        return bool((await self._state()).get("enabled"))

    async def is_disabled(self, **_kwargs: Any) -> bool:
        return not (await self.is_enabled())

    async def is_checked(self, **_kwargs: Any) -> bool:
        return bool((await self._state()).get("checked"))

    async def wait_for(self, *, state: str = "visible", timeout: float | None = None) -> None:
        to_ms = int(timeout) if timeout is not None else 30_000
        await self._page._bridge.call(  # noqa: SLF001
            "locator_wait_for",
            {
                "pageId": self._page._page_id,  # noqa: SLF001
                "chain": list(self._chain),
                "state": state,
                "timeout": to_ms,
            },
            timeout=max(30.0, (to_ms / 1000.0) + 10.0),
        )

    async def bounding_box(self) -> dict[str, float] | None:
        res = await self._locator_query("bounding_box")
        if res.get("missing"):
            return None
        return res.get("rect")

    async def inner_text(self, **_kwargs: Any) -> str:
        res = await self._locator_query("inner_text")
        if res.get("missing"):
            msg = "Locator matched no elements"
            raise PlaywrightError(msg)
        return str(res.get("value") or "")

    async def text_content(self, **_kwargs: Any) -> str | None:
        res = await self._locator_query("text_content")
        if res.get("missing"):
            msg = "Locator matched no elements"
            raise PlaywrightError(msg)
        val = res.get("value")
        return None if val is None else str(val)

    async def input_value(self, **_kwargs: Any) -> str:
        res = await self._locator_query("input_value")
        if res.get("missing"):
            msg = "Locator matched no elements"
            raise PlaywrightError(msg)
        return str(res.get("value") or "")

    async def get_attribute(self, name: str, **_kwargs: Any) -> str | None:
        res = await self._locator_query("get_attribute", arg={"name": name})
        if res.get("missing"):
            return None
        val = res.get("value")
        return None if val is None else str(val)

    async def all_text_contents(self) -> list[str]:
        res = await self._locator_query("all_text_contents")
        raw_texts = cast("list[Any]", res.get("texts") or [])
        return [str(t) for t in raw_texts]

    async def all_inner_texts(self) -> list[str]:
        res = await self._locator_query("all_inner_texts")
        raw_texts = cast("list[Any]", res.get("texts") or [])
        return [str(t) for t in raw_texts]

    async def evaluate(
        self, expression: str, arg: Any = _UNSET, /, *, timeout: float | None = None
    ) -> Any:
        to_s = max(15.0, (timeout / 1000.0) + 5.0) if timeout is not None else 30.0
        res = await self._locator_query(
            "evaluate",
            arg={
                "expression": expression,
                "hasArg": arg is not _UNSET,
                "arg": None if arg is _UNSET else arg,
            },
            timeout=to_s,
        )
        if res.get("missing"):
            msg = "Locator matched no elements"
            raise PlaywrightError(msg)
        return res.get("result")


class EgoLocator(_EgoLocatorChainMixin, _EgoLocatorQueryMixin):
    """Chainable Playwright Locator-compatible proxy."""

    def __init__(self, page: EgoPage, chain: tuple[dict[str, Any], ...]) -> None:
        self._page = page
        self._chain = chain

    async def _run_locator_handlers(self) -> None:
        if self._page._running_locator_handler:  # noqa: SLF001
            return
        self._page._running_locator_handler = True  # noqa: SLF001
        try:
            for loc, handler in list(self._page._locator_handlers):  # noqa: SLF001
                try:
                    if await loc.count() > 0 and await loc.is_visible():
                        res = handler(loc)
                        if asyncio.iscoroutine(res):
                            await res
                except Exception as exc:  # noqa: BLE001
                    log.debug("ego_locator.handler_error", error=type(exc).__name__)
        finally:
            self._page._running_locator_handler = False  # noqa: SLF001

    async def click(
        self,
        *,
        timeout: float | None = None,
        force: bool = False,
        button: str = "left",
        click_count: int = 1,
        **_kwargs: Any,
    ) -> None:
        to_ms = int(timeout) if timeout is not None else 30_000
        armed = self._page._armed_file_chooser  # noqa: SLF001
        if armed is not None and not armed.value.done():
            res = await self._page._bridge.call(  # noqa: SLF001
                "click_with_file_chooser",
                {
                    "pageId": self._page._page_id,  # noqa: SLF001
                    "chain": list(self._chain),
                    "timeout": armed._timeout_ms,  # noqa: SLF001
                },
                timeout=max(30.0, (armed._timeout_ms / 1000.0) + 10.0),  # noqa: SLF001
            )
            chooser = EgoFileChooser(
                self._page._bridge,  # noqa: SLF001
                self._page._page_id,  # noqa: SLF001
                str(res["chooserId"]),
            )
            if not armed.value.done():
                armed.value.set_result(chooser)
            return

        await self._run_locator_handlers()
        await self._page._bridge.call(  # noqa: SLF001
            "locator_click",
            {
                "pageId": self._page._page_id,  # noqa: SLF001
                "chain": list(self._chain),
                "timeout": to_ms,
                "force": force,
                "button": button,
                "clickCount": click_count,
            },
            timeout=max(30.0, (to_ms / 1000.0) + 10.0),
        )

    async def hover(self, *, timeout: float | None = None, **_kwargs: Any) -> None:
        to_ms = int(timeout) if timeout is not None else 30_000
        await self._page._bridge.call(  # noqa: SLF001
            "locator_hover",
            {"pageId": self._page._page_id, "chain": list(self._chain), "timeout": to_ms},  # noqa: SLF001
            timeout=max(30.0, (to_ms / 1000.0) + 10.0),
        )

    async def fill(self, value: str, *, timeout: float | None = None, **_kwargs: Any) -> None:
        to_ms = int(timeout) if timeout is not None else 30_000
        await self._page._bridge.call(  # noqa: SLF001
            "locator_fill",
            {
                "pageId": self._page._page_id,  # noqa: SLF001
                "chain": list(self._chain),
                "value": value,
                "timeout": to_ms,
            },
            timeout=max(30.0, (to_ms / 1000.0) + 10.0),
        )

    async def clear(self, *, timeout: float | None = None, **_kwargs: Any) -> None:
        await self.fill("", timeout=timeout)

    async def type(
        self, text: str, *, delay: int | None = None, timeout: float | None = None
    ) -> None:
        to_ms = int(timeout) if timeout is not None else 30_000
        await self._page._bridge.call(  # noqa: SLF001
            "locator_type",
            {
                "pageId": self._page._page_id,  # noqa: SLF001
                "chain": list(self._chain),
                "text": text,
                "delay": delay,
                "timeout": to_ms,
            },
            timeout=max(30.0, (to_ms / 1000.0) + 10.0),
        )

    async def press_sequentially(
        self, text: str, *, delay: int | None = None, timeout: float | None = None
    ) -> None:
        await self.type(text, delay=delay, timeout=timeout)

    async def press(self, key: str, *, timeout: float | None = None) -> None:
        to_ms = int(timeout) if timeout is not None else 30_000
        await self._page._bridge.call(  # noqa: SLF001
            "locator_press",
            {
                "pageId": self._page._page_id,  # noqa: SLF001
                "chain": list(self._chain),
                "key": key,
                "timeout": to_ms,
            },
            timeout=max(30.0, (to_ms / 1000.0) + 10.0),
        )

    async def check(self, *, timeout: float | None = None) -> None:
        to_ms = int(timeout) if timeout is not None else 30_000
        await self._page._bridge.call(  # noqa: SLF001
            "locator_check",
            {"pageId": self._page._page_id, "chain": list(self._chain), "timeout": to_ms},  # noqa: SLF001
            timeout=max(30.0, (to_ms / 1000.0) + 10.0),
        )

    async def focus(self) -> None:
        await self._page._bridge.call(  # noqa: SLF001
            "locator_query",
            {"pageId": self._page._page_id, "chain": list(self._chain), "query": "focus"},  # noqa: SLF001
        )

    async def scroll_into_view_if_needed(self, **_kwargs: Any) -> None:
        await self._page._bridge.call(  # noqa: SLF001
            "locator_query",
            {
                "pageId": self._page._page_id,  # noqa: SLF001
                "chain": list(self._chain),
                "query": "scroll_and_rect",
            },
        )

    async def set_input_files(
        self, files: str | Path | list[str | Path], *, timeout: float | None = None
    ) -> None:
        to_ms = int(timeout) if timeout is not None else 30_000
        file_list = [str(f) for f in files] if isinstance(files, (list, tuple)) else [str(files)]
        await self._page._bridge.call(  # noqa: SLF001
            "locator_set_input_files",
            {
                "pageId": self._page._page_id,  # noqa: SLF001
                "chain": list(self._chain),
                "files": file_list,
                "timeout": to_ms,
            },
            timeout=max(30.0, (to_ms / 1000.0) + 10.0),
        )


class _EgoPageQueryMixin:
    """Query, wait, evaluation, screenshot, and locator helpers for ``EgoPage``."""

    _bridge: _EgoBridgeClient
    _page_id: str
    url: str

    async def title(self) -> str:
        res = await self._bridge.call("title", {"pageId": self._page_id})
        return str(res.get("title") or "")

    async def content(self) -> str:
        res = await self._bridge.call("content", {"pageId": self._page_id})
        return str(res.get("content") or "")

    async def evaluate(self, expression: str, arg: Any = _UNSET, /, **_kwargs: Any) -> Any:
        res = await self._bridge.call(
            "evaluate",
            {
                "pageId": self._page_id,
                "expression": expression,
                "hasArg": arg is not _UNSET,
                "arg": None if arg is _UNSET else arg,
            },
            timeout=30.0,
        )
        return res.get("result")

    async def eval_on_selector_all(self, selector: str, expression: str, arg: Any = _UNSET) -> Any:
        res = await self._bridge.call(
            "eval_on_selector_all",
            {
                "pageId": self._page_id,
                "selector": selector,
                "expression": expression,
                "hasArg": arg is not _UNSET,
                "arg": None if arg is _UNSET else arg,
            },
            timeout=30.0,
        )
        return res.get("result")

    async def wait_for_load_state(
        self, state: str = "load", *, timeout: float | None = None
    ) -> None:
        to_ms = int(timeout) if timeout is not None else 30_000
        await self._bridge.call(
            "wait_for_load_state",
            {"pageId": self._page_id, "state": state, "timeout": to_ms},
            timeout=max(30.0, (to_ms / 1000.0) + 10.0),
        )

    async def wait_for_function(
        self, expression: str, arg: Any = _UNSET, *, timeout: float | None = None
    ) -> None:
        to_ms = int(timeout) if timeout is not None else 30_000
        await self._bridge.call(
            "wait_for_function",
            {
                "pageId": self._page_id,
                "expression": expression,
                "hasArg": arg is not _UNSET,
                "arg": None if arg is _UNSET else arg,
                "timeout": to_ms,
            },
            timeout=max(30.0, (to_ms / 1000.0) + 10.0),
        )

    async def wait_for_url(
        self, url_matcher: Any, *, timeout: float | None = None, **_kwargs: Any
    ) -> None:
        to_s = (timeout / 1000.0) if timeout is not None else 30.0
        deadline = asyncio.get_running_loop().time() + to_s
        while True:
            res = await self._bridge.call("url", {"pageId": self._page_id}, timeout=10.0)
            live = str(res.get("url") or self.url)
            self.url = live
            if _url_matches(url_matcher, live):
                return
            if asyncio.get_running_loop().time() >= deadline:
                msg = f"Timeout {int(to_s * 1000)}ms waiting for URL"
                raise PlaywrightTimeoutError(msg)
            await asyncio.sleep(0.1)

    async def wait_for_timeout(self, timeout_ms: float) -> None:
        await asyncio.sleep(max(0.0, timeout_ms / 1000.0))

    async def screenshot(
        self, *, path: str | Path | None = None, full_page: bool = False, **_kwargs: Any
    ) -> bytes:
        out_path = str(Path(path).resolve()) if path is not None else None
        res = await self._bridge.call(
            "screenshot",
            {"pageId": self._page_id, "path": out_path, "fullPage": full_page},
            timeout=25.0,
        )
        saved = Path(str(res["path"]))
        if saved.is_file():
            return saved.read_bytes()
        return b""

    def locator(self, selector: str) -> EgoLocator:
        return EgoLocator(cast("EgoPage", self), ({"kind": "locator", "selector": selector},))

    def get_by_role(self, role: str, *, name: str | re.Pattern[str] | None = None) -> EgoLocator:
        step: dict[str, Any] = {"kind": "role", "role": role}
        if name is not None:
            step["name"] = _serialize_text_spec(name)
        return EgoLocator(cast("EgoPage", self), (step,))

    def get_by_text(self, text: str | re.Pattern[str], *, exact: bool = False) -> EgoLocator:
        return EgoLocator(
            cast("EgoPage", self),
            ({"kind": "text", "text": _serialize_text_spec(text, exact=exact)},),
        )

    def get_by_alt_text(self, text: str | re.Pattern[str], *, exact: bool = False) -> EgoLocator:
        return EgoLocator(
            cast("EgoPage", self),
            ({"kind": "alt_text", "text": _serialize_text_spec(text, exact=exact)},),
        )

    def frame_locator(self, selector: str) -> EgoLocator:
        return EgoLocator(
            cast("EgoPage", self),
            ({"kind": "frame", "chain": [{"kind": "locator", "selector": selector}]},),
        )


class EgoPage(_EgoPageQueryMixin):
    """Playwright Page-compatible proxy over one page inside an Ego TaskSpace."""

    def __init__(self, bridge: _EgoBridgeClient, context: EgoBrowserContext, page_id: str) -> None:
        self._bridge = bridge
        self.context = context
        self._page_id = page_id
        self.url = "about:blank"
        self._closed = False
        self._listeners: dict[str, list[Callable[..., Any]]] = {}
        self._routes: list[tuple[Any, Callable[..., Any]]] = []
        self._locator_handlers: list[tuple[EgoLocator, Callable[..., Any]]] = []
        self._running_locator_handler = False
        self._requests_by_id: dict[str, EgoRequest] = {}
        self._armed_file_chooser: _ExpectFileChooserCM | None = None
        self.keyboard = EgoKeyboard(bridge, page_id)
        self.mouse = EgoMouse(bridge, page_id)
        self.request = EgoAPIRequestContext(bridge, lambda: self._page_id)

    def is_closed(self) -> bool:
        return self._closed

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._bridge.call("close_page", {"pageId": self._page_id}, timeout=10.0)

    def on(self, event: str, handler: Callable[..., Any]) -> None:
        self._listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler: Callable[..., Any]) -> None:
        handlers = self._listeners.get(event)
        if handlers and handler in handlers:
            handlers.remove(handler)

    def _emit(self, event: str, arg: Any) -> None:
        for handler in list(self._listeners.get(event, [])):
            try:
                res = handler(arg)
                if asyncio.iscoroutine(res):
                    self._bridge.spawn_bg(res)
            except Exception as exc:  # noqa: BLE001
                log.debug("ego_page.listener_error", event=event, error=type(exc).__name__)

    async def _sync_fetch_interception(self) -> None:
        handlers = [*self._routes, *self.context._routes]  # noqa: SLF001
        params: dict[str, Any] = {"pageId": self._page_id, "enabled": bool(handlers)}
        if handlers:
            patterns = _cdp_fetch_patterns(handlers)
            if patterns is not None:
                params["patterns"] = patterns
        await self._bridge.call("set_fetch_interception", params, timeout=15.0)

    async def route(self, url_pattern: Any, handler: Callable[..., Any]) -> None:
        self._routes.append((url_pattern, handler))
        await self._sync_fetch_interception()

    async def unroute(self, url_pattern: Any, handler: Callable[..., Any] | None = None) -> None:
        self._routes = [
            (pat, fn)
            for pat, fn in self._routes
            if not (pat == url_pattern and (handler is None or fn is handler))
        ]
        await self._sync_fetch_interception()

    async def _handle_route_paused(self, msg: dict[str, Any]) -> None:
        fetch_request_id = str(msg["fetchRequestId"])
        network_id = msg.get("networkId")
        req: EgoRequest | None = self._requests_by_id.get(str(network_id)) if network_id else None
        if req is None:
            req = EgoRequest(
                url=str(msg.get("url") or ""),
                method=str(msg.get("method") or "GET"),
                post_data=msg.get("postData"),
                headers=_normalize_headers(msg.get("headers")),
                resource_type=str(msg.get("resourceType") or ""),
            )
            if network_id:
                self._requests_by_id[str(network_id)] = req

        route = EgoRoute(
            bridge=self._bridge,
            page_id=self._page_id,
            fetch_request_id=fetch_request_id,
            request=req,
        )
        try:
            handlers = [*self._routes, *self.context._routes]  # noqa: SLF001
            for pattern, fn in reversed(handlers):
                if _url_matches(pattern, req.url):
                    res = fn(route, req)
                    if asyncio.iscoroutine(res):
                        await res
                    if route.handled:
                        break
        except Exception as exc:  # noqa: BLE001
            log.warning("ego_page.route_handler_error", error=type(exc).__name__)
        finally:
            if not route.handled:
                await route.continue_()

    def _handle_request_event(self, msg: dict[str, Any]) -> None:
        req_id = str(msg.get("requestId") or "")
        req = self._requests_by_id.get(req_id)
        if req is None:
            req = EgoRequest(
                url=str(msg.get("url") or ""),
                method=str(msg.get("method") or "GET"),
                post_data=msg.get("postData"),
                headers=_normalize_headers(msg.get("headers")),
                resource_type=str(msg.get("resourceType") or ""),
            )
            if req_id:
                self._requests_by_id[req_id] = req
        elif msg.get("postData") is not None:
            req.post_data = msg.get("postData")
        self._emit("request", req)

    def _handle_response_event(self, msg: dict[str, Any]) -> None:
        req_id = str(msg.get("requestId") or "")
        req = self._requests_by_id.pop(req_id, None)
        resp = EgoResponse(
            bridge=self._bridge,
            page_id=self._page_id,
            request_id=req_id,
            url=str(msg.get("url") or ""),
            status=int(msg.get("status") or 0),
            status_text=str(msg.get("statusText") or ""),
            headers=msg.get("headers") or {},
            request=req,
        )
        self._emit("response", resp)

    def _handle_bridge_event(self, msg: dict[str, Any]) -> None:
        ev = msg.get("event")
        if ev == "navigated":
            url = str(msg.get("url") or "")
            if url:
                self.url = url
        elif ev == "request":
            self._handle_request_event(msg)
        elif ev == "response":
            self._handle_response_event(msg)
        elif ev == "requestfailed":
            req_id = str(msg.get("requestId") or "")
            req = self._requests_by_id.pop(req_id, None)
            if req is not None:
                self._emit("requestfailed", req)
        elif ev == "route_paused":
            self._bridge.spawn_bg(self._handle_route_paused(msg))

    async def goto(
        self,
        url: str,
        *,
        wait_until: str | None = None,
        timeout: float | None = None,
        referer: str | None = None,
    ) -> None:
        to_ms = int(timeout) if timeout is not None else 30_000
        res = await self._bridge.call(
            "goto",
            {
                "pageId": self._page_id,
                "url": url,
                "waitUntil": wait_until or "load",
                "timeout": to_ms,
                "referer": referer,
            },
            timeout=max(30.0, (to_ms / 1000.0) + 15.0),
        )
        if res and res.get("url"):
            self.url = str(res["url"])

    async def reload(self, *, wait_until: str | None = None, timeout: float | None = None) -> None:
        to_ms = int(timeout) if timeout is not None else 30_000
        res = await self._bridge.call(
            "reload",
            {"pageId": self._page_id, "waitUntil": wait_until or "load", "timeout": to_ms},
            timeout=max(30.0, (to_ms / 1000.0) + 15.0),
        )
        if res and res.get("url"):
            self.url = str(res["url"])

    async def title(self) -> str:
        res = await self._bridge.call("title", {"pageId": self._page_id})
        return str(res.get("title") or "")

    async def content(self) -> str:
        res = await self._bridge.call("content", {"pageId": self._page_id})
        return str(res.get("content") or "")

    async def bring_to_front(self) -> None:
        await self._bridge.call("bring_to_front", {"pageId": self._page_id})

    async def add_locator_handler(
        self, locator: EgoLocator, handler: Callable[[EgoLocator], Any]
    ) -> None:
        self._locator_handlers.append((locator, handler))

    async def remove_locator_handler(self, locator: EgoLocator) -> None:
        self._locator_handlers = [
            (loc, fn)
            for loc, fn in self._locator_handlers
            if loc._chain != locator._chain  # noqa: SLF001
        ]

    def expect_file_chooser(self, *, timeout: float = 30_000) -> _ExpectFileChooserCM:
        return _ExpectFileChooserCM(self, int(timeout))


class EgoBrowserContext:
    """Playwright BrowserContext-compatible wrapper over an Ego TaskSpace."""

    def __init__(self, bridge: _EgoBridgeClient) -> None:
        self._bridge = bridge
        self.pages: list[EgoPage] = []
        self._routes: list[tuple[Any, Callable[..., Any]]] = []
        self.browser = None
        self.request = EgoAPIRequestContext(
            bridge,
            lambda: self.pages[0]._page_id if self.pages else "p1",  # noqa: SLF001
        )

    def _init_default_page(self, page_ids: list[str]) -> None:
        for pid in page_ids:
            p = EgoPage(self._bridge, self, pid)
            self._bridge.register_page(p)
            self.pages.append(p)

    async def new_page(self) -> EgoPage:
        res = await self._bridge.call("new_page", {}, timeout=20.0)
        pid = str(res["pageId"])
        p = EgoPage(self._bridge, self, pid)
        self._bridge.register_page(p)
        self.pages.append(p)
        if self._routes:
            await p._sync_fetch_interception()  # noqa: SLF001
        return p

    async def add_init_script(self, script: str) -> None:
        for p in self.pages:
            await self._bridge.call(
                "add_init_script",
                {"pageId": p._page_id, "source": script},  # noqa: SLF001
                timeout=10.0,
            )

    async def cookies(self, *_args: Any) -> list[dict[str, Any]]:
        return []

    async def add_cookies(self, *_args: Any) -> None:
        return None

    async def route(self, url_pattern: Any, handler: Callable[..., Any]) -> None:
        self._routes.append((url_pattern, handler))
        for p in self.pages:
            if not p.is_closed():
                await p._sync_fetch_interception()  # noqa: SLF001

    async def unroute(self, url_pattern: Any, handler: Callable[..., Any] | None = None) -> None:
        self._routes = [
            (pat, fn)
            for pat, fn in self._routes
            if not (pat == url_pattern and (handler is None or fn is handler))
        ]
        for p in self.pages:
            if not p.is_closed():
                await p._sync_fetch_interception()  # noqa: SLF001

    def on(self, *_args: Any) -> None:
        return None

    def remove_listener(self, *_args: Any) -> None:
        return None

    async def close(self) -> None:
        await self._bridge.close()


class _EgoChromiumLauncher:
    def __init__(self, pw: EgoPlaywright) -> None:
        self._pw = pw

    async def launch_persistent_context(self, *_args: Any, **_kwargs: Any) -> EgoBrowserContext:
        return await self._pw.open_context()


class EgoPlaywright:
    """Playwright ``async_playwright()`` drop-in manager backed by ``ego-browser``."""

    def __init__(self) -> None:
        self.chromium = _EgoChromiumLauncher(self)
        self._contexts: list[EgoBrowserContext] = []

    async def open_context(self) -> EgoBrowserContext:
        """Start an isolated ``ego-browser`` TaskSpace context in the running browser."""
        bridge = _EgoBridgeClient()
        info = await bridge.start()
        ctx = EgoBrowserContext(bridge)
        ctx._init_default_page(list(info.get("pageIds") or ["p1"]))  # noqa: SLF001
        self._contexts.append(ctx)
        return ctx

    async def start(self) -> EgoPlaywright:
        return self

    async def stop(self) -> None:
        for ctx in list(self._contexts):
            with contextlib.suppress(Exception):
                await ctx.close()
        self._contexts.clear()

    async def __aenter__(self) -> EgoPlaywright:
        return await self.start()

    async def __aexit__(self, *_args: Any) -> None:
        await self.stop()


def async_ego_playwright() -> EgoPlaywright:
    """Factory matching ``playwright.async_api.async_playwright``."""
    return EgoPlaywright()


def ego_cli_exists() -> bool:
    """Quick availability helper for tests/callers."""
    return resolved_ego_cli() is not None
