"""EgoBrowserStrategy — Google Flow sign-in driven through Ego browser (ego lite)."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import structlog

from gflow_cli.browser_manager import is_ego_available, is_ego_cli_available, resolved_ego_binary
from gflow_cli.config import BrowserEngine, get_settings
from gflow_cli.errors import ConfigurationError
from gflow_cli.profile_lease import ProfileLease

from .real_chrome import (
    RealChromeStrategy,
    _console,  # pyright: ignore[reportPrivateUsage]
    _login_timeout_error,  # pyright: ignore[reportPrivateUsage]
    _validate_profile_dir,  # pyright: ignore[reportPrivateUsage]
)

if TYPE_CHECKING:
    from pathlib import Path

logger = structlog.get_logger(__name__)


class EgoBrowserStrategy(RealChromeStrategy):
    """Login strategy driving Ego browser (``ego lite``) via SDK TaskSpaces or executable."""

    name = "ego"
    _display_name = "Ego browser"
    _short_name = "Ego"

    def _should_use_ego_sdk(self) -> bool:
        if get_settings().browser_engine == BrowserEngine.EGO:
            return True
        return (
            not is_ego_available()
            and resolved_ego_binary() is None
            and is_ego_cli_available()
        )

    async def login(self, profile_dir: Path, headless: bool) -> None:
        if self._should_use_ego_sdk():
            await self._login_ego_sdk(profile_dir)
            return
        await super().login(profile_dir, headless)

    async def _login_ego_sdk(self, profile_dir: Path) -> None:
        from gflow_cli.api._ego_engine import async_ego_playwright
        from gflow_cli.api.transports.migrated_composer import NEW_PROJECT_BUTTON

        settings = get_settings()
        _validate_profile_dir(profile_dir, settings)
        profile_dir.mkdir(parents=True, exist_ok=True)

        if not is_ego_cli_available():
            msg = (
                "ego-browser CLI not found. Install ego-browser, set GFLOW_CLI_EGO_CLI, "
                "or switch GFLOW_CLI_BROWSER_ENGINE back to 'playwright'."
            )
            raise ConfigurationError(msg)

        logger.info("auth_login_started", profile_dir=str(profile_dir), strategy="ego-sdk")
        _console.print(
            "\n[bold cyan]EGO TASKSPACE SIGN-IN[/bold cyan]: "
            "Opening Flow inside your running Ego browser (default profile)..."
        )

        async with ProfileLease(profile_dir), async_ego_playwright() as pw:
            ctx = await pw.open_context()
            try:
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                await page.goto(
                    "https://flow.google.com/",
                    wait_until="domcontentloaded",
                    timeout=60_000,
                )
                deadline = asyncio.get_running_loop().time() + float(self._timeout_seconds)
                prompted = False
                while True:
                    landed = urlsplit(page.url)
                    if (landed.scheme, landed.netloc, landed.path) == (
                        "https",
                        "flow.google.com",
                        "/",
                    ):
                        wiz_expr = (
                            "() => Boolean(window.WIZ_global_data && "
                            "window.WIZ_global_data.SNlM0e)"
                        )
                        has_wiz = bool(await page.evaluate(wiz_expr))
                        btn = page.locator(NEW_PROJECT_BUTTON).first
                        has_btn = (await btn.count()) > 0 and await btn.is_visible()
                        if has_wiz and has_btn:
                            _console.print(
                                "[bold green]Signed in.[/bold green] "
                                "Verifying Flow TaskSpace session..."
                            )
                            break
                    if not prompted:
                        prompted = True
                        _console.print(
                            "[yellow]Waiting for Flow workspace sign-in in Ego browser.[/yellow] "
                            "Complete sign-in in the open Flow tab; gflow will detect it "
                            "automatically."
                        )
                    if asyncio.get_running_loop().time() >= deadline:
                        raise _login_timeout_error(self._timeout_seconds, self._short_name)
                    await asyncio.sleep(1.5)
            finally:
                await ctx.close()

        await self._verify_and_record(
            profile_dir,
            strategy_marker="ego-sdk",
            ego_session_marker=True,
        )

    def _is_owned_launch_available(self) -> bool:
        return is_ego_available()

    def _owned_launch_target(self) -> dict[str, str | None]:
        exe = resolved_ego_binary()
        if exe is None:
            msg = "Ego browser binary not found."
            raise ConfigurationError(msg)
        return {"executable_path": exe}

    def _find_subprocess_executable(self) -> str | None:
        return resolved_ego_binary()

    def _missing_subprocess_executable_message(self) -> str:
        return (
            "Ego browser not found on system. "
            "Install ego lite, set GFLOW_CLI_EGO_BINARY, or use '--browser internal'."
        )
