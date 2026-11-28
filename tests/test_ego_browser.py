"""Unit tests for native Ego browser (ego lite) support across gflow-cli."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from click.testing import CliRunner
from structlog.testing import capture_logs

import gflow_cli.browser_manager as bm
from gflow_cli.api.client import FlowApiClient
from gflow_cli.api.transports.ui_automation import UiAutomationTransport
from gflow_cli.auth import AuthStrategyFactory
from gflow_cli.auth import cookies as cookies_mod
from gflow_cli.auth import renew as renew_mod
from gflow_cli.auth import status as auth_status
from gflow_cli.auth import verification as verification_mod
from gflow_cli.auth.ego_browser import EgoBrowserStrategy
from gflow_cli.auth.internal_chromium import login_launch_kwargs
from gflow_cli.auth.verification import (
    FlowSessionOutcome,
    FlowSessionStatus,
    _verify_migrated_host_fallback,
)
from gflow_cli.cli import main
from gflow_cli.config import BrowserEngine, Settings, reset_settings
from gflow_cli.errors import AuthMissingError, ConfigurationError, ProfileEngineDowngradeError
from gflow_cli.services.doctor import _check_browsers_missing


def _mock_playwright_cm() -> tuple[MagicMock, MagicMock, MagicMock]:
    page = MagicMock(name="page")
    page.url = "https://labs.google/fx/tools/flow"
    page.goto = AsyncMock()
    page.wait_for_load_state = AsyncMock()
    page.evaluate = AsyncMock(return_value=False)
    page.is_closed = MagicMock(return_value=False)
    resp = MagicMock(
        status=200,
        text=AsyncMock(return_value='{"user": {"email": "u@example.com"}}'),
    )
    page.request.get = AsyncMock(return_value=resp)

    ctx = MagicMock(name="ctx")
    ctx.pages = [page]
    ctx.new_page = AsyncMock(return_value=page)
    ctx.cookies = AsyncMock(
        return_value=[{"name": "SAPISID", "value": "x", "domain": ".google.com"}],
    )
    ctx.add_init_script = AsyncMock()
    ctx.close = AsyncMock()

    pw = MagicMock(name="pw")
    pw.chromium.launch_persistent_context = AsyncMock(return_value=ctx)
    cm = MagicMock(name="cm")
    cm.__aenter__ = AsyncMock(return_value=pw)
    cm.__aexit__ = AsyncMock(return_value=False)
    return MagicMock(return_value=cm), pw, ctx


class TestEgoBinaryDiscovery:
    def test_env_var_overrides(self, tmp_path: Path) -> None:
        custom = str(tmp_path / "ego-custom")
        with patch.dict(os.environ, {"GFLOW_CLI_EGO_BINARY": custom}, clear=False):
            assert bm._find_ego_binary() == custom  # noqa: SLF001

        env_no_primary = {k: v for k, v in os.environ.items() if k != "GFLOW_CLI_EGO_BINARY"}
        env_no_primary["EGO_BINARY"] = custom
        with patch.dict(os.environ, env_no_primary, clear=True):
            assert bm._find_ego_binary() == custom  # noqa: SLF001

    def test_settings_ego_binary_fallback(self, tmp_path: Path) -> None:
        exe = tmp_path / "ego lite"
        exe.write_text("", encoding="utf-8")
        env_clean = {
            k: v for k, v in os.environ.items() if k not in ("GFLOW_CLI_EGO_BINARY", "EGO_BINARY")
        }
        with (
            patch.dict(os.environ, env_clean, clear=True),
            patch("gflow_cli.config.get_settings", return_value=Settings(ego_binary=exe)),
        ):
            assert bm._find_ego_binary() == str(exe)  # noqa: SLF001

    def test_darwin_standard_path_discovery(self) -> None:
        env_clean = {
            k: v for k, v in os.environ.items() if k not in ("GFLOW_CLI_EGO_BINARY", "EGO_BINARY")
        }

        def _exists(self: Path) -> bool:
            return str(self) == "/Applications/ego lite.app/Contents/MacOS/ego lite"

        with (
            patch.dict(os.environ, env_clean, clear=True),
            patch("sys.platform", "darwin"),
            patch("gflow_cli.browser_manager.shutil.which", return_value=None),
            patch.object(Path, "exists", _exists),
        ):
            assert bm._find_ego_binary() == "/Applications/ego lite.app/Contents/MacOS/ego lite"  # noqa: SLF001

    def test_missing_ego_raises_configuration_error_and_safe_wrappers(self) -> None:
        env_clean = {
            k: v
            for k, v in os.environ.items()
            if k not in ("GFLOW_CLI_EGO_BINARY", "EGO_BINARY", "LOCALAPPDATA")
        }
        with (
            patch.dict(os.environ, env_clean, clear=True),
            patch("gflow_cli.browser_manager.shutil.which", return_value=None),
            patch.object(Path, "exists", return_value=False),
        ):
            with pytest.raises(ConfigurationError, match="GFLOW_CLI_EGO_BINARY"):
                bm._find_ego_binary()  # noqa: SLF001
            assert bm.is_ego_available() is False
            assert bm.resolved_ego_binary() is None

    def test_resolved_ego_cli_discovery(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cli = tmp_path / "ego-browser"
        cli.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        cli.chmod(0o755)

        monkeypatch.setenv("GFLOW_CLI_EGO_CLI", str(cli))
        assert bm.resolved_ego_cli() == str(cli)
        assert bm.is_ego_cli_available() is True

        monkeypatch.delenv("GFLOW_CLI_EGO_CLI", raising=False)
        monkeypatch.delenv("EGO_BROWSER_CLI", raising=False)
        with patch("gflow_cli.config.get_settings", return_value=Settings(ego_cli=cli)):
            assert bm.resolved_ego_cli() == str(cli)

        with patch("gflow_cli.config.get_settings", return_value=Settings(ego_cli=None)):
            monkeypatch.setattr("gflow_cli.browser_manager.shutil.which", lambda _n: str(cli))
            assert bm.resolved_ego_cli() == str(cli)

            monkeypatch.setattr("gflow_cli.browser_manager.shutil.which", lambda _n: None)
            with patch.object(bm.Path, "home", return_value=tmp_path / "empty_home"):
                assert bm.resolved_ego_cli() is None
                assert bm.is_ego_cli_available() is False


class TestLaunchTargetAndGuard:
    def test_launch_browser_kwargs_for_ego_profile(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / ".gflow_browser_strategy").write_text("ego", encoding="utf-8")
        assert bm.ego_strategy_requested(tmp_path) is True
        assert bm.chrome_strategy_requested(tmp_path) is False

        monkeypatch.setattr(bm, "resolved_ego_binary", lambda: "/fake/ego")
        assert bm.launch_browser_kwargs_for_profile(tmp_path) == {
            "channel": None,
            "executable_path": "/fake/ego",
        }

        monkeypatch.setattr(bm, "resolved_ego_binary", lambda: None)
        with capture_logs() as logs:
            assert bm.launch_browser_kwargs_for_profile(tmp_path) == {"channel": None}
        assert any(e["event"] == "browser_manager.ego_marker_but_unavailable" for e in logs)

    def test_ego_sdk_strategy_marker_and_disable_features_for_ego_engine(
        self, tmp_path: Path
    ) -> None:
        sdk_dir = tmp_path / "sdk"
        sdk_dir.mkdir()
        (sdk_dir / ".gflow_browser_strategy").write_text("ego-sdk", encoding="utf-8")
        assert bm.ego_sdk_strategy_requested(sdk_dir) is True
        assert bm.ego_strategy_requested(sdk_dir) is True

        legacy_dir = tmp_path / "legacy"
        legacy_dir.mkdir()
        (legacy_dir / ".gflow_browser_strategy").write_text("ego", encoding="utf-8")
        assert bm.ego_sdk_strategy_requested(legacy_dir) is False
        assert bm.ego_strategy_requested(legacy_dir) is True

        assert bm.disable_features_args(BrowserEngine.EGO) == ()

    def test_engine_downgrade_guard_skipped_for_executable_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "Last Version").write_text("999.0.0.0", encoding="utf-8")
        monkeypatch.setattr(bm, "installed_chromium_version", lambda: "149.0.7827.55")
        bm.ensure_profile_engine_compatible(tmp_path, channel=None, executable_path="/fake/ego")
        with pytest.raises(ProfileEngineDowngradeError):
            bm.ensure_profile_engine_compatible(tmp_path, channel=None)

    def test_login_launch_kwargs_with_executable_path(self, tmp_path: Path) -> None:
        kwargs = login_launch_kwargs(tmp_path, headless=False, executable_path="/fake/ego")
        assert kwargs["channel"] is None
        assert kwargs["executable_path"] == "/fake/ego"
        assert "--disable-blink-features=AutomationControlled" in kwargs["args"]
        assert "--password-store=basic" in kwargs["args"]
        assert kwargs["ignore_default_args"] == ["--enable-automation"]


class TestEgoBrowserStrategy:
    @pytest.mark.asyncio
    async def test_owned_browser_login_writes_ego_marker(self, tmp_path: Path) -> None:
        gflow_home = tmp_path / "gflow_home"
        gflow_home.mkdir()
        profile_dir = gflow_home / "profile_default"
        ap, pw, ctx = _mock_playwright_cm()
        verified = FlowSessionStatus(
            outcome=FlowSessionOutcome.AUTHENTICATED,
            user_email="ego@example.com",
            source="ego",
        )

        with (
            patch("gflow_cli.auth.real_chrome.get_settings") as mock_settings,
            patch("gflow_cli.auth.ego_browser.is_ego_available", return_value=True),
            patch("gflow_cli.auth.ego_browser.resolved_ego_binary", return_value="/fake/ego"),
            patch("gflow_cli.auth.strategies.async_playwright", ap),
            patch(
                "gflow_cli.auth.real_chrome.verify_flow_profile",
                AsyncMock(return_value=verified),
            ),
            patch("gflow_cli.auth.real_chrome.asyncio.sleep", AsyncMock()),
        ):
            mock_settings.return_value.home = gflow_home
            mock_settings.return_value.browser_proxy = None
            await EgoBrowserStrategy().login(profile_dir, headless=False)

        ctx.close.assert_awaited()
        launch_kw = pw.chromium.launch_persistent_context.call_args.kwargs
        assert launch_kw["executable_path"] == "/fake/ego"
        assert launch_kw["channel"] is None
        assert (profile_dir / ".gflow_browser_strategy").read_text(encoding="utf-8") == "ego"
        assert (profile_dir / ".gflow_account").read_text(encoding="utf-8") == "ego@example.com"

    @pytest.mark.asyncio
    async def test_unverified_login_rolls_back_ego_marker(self, tmp_path: Path) -> None:
        gflow_home = tmp_path / "gflow_home"
        gflow_home.mkdir()
        profile_dir = gflow_home / "profile_default"
        ap, _pw, _ctx = _mock_playwright_cm()
        unverified = FlowSessionStatus(
            outcome=FlowSessionOutcome.NO_SESSION,
            user_email=None,
            source="ego",
        )

        with (
            patch("gflow_cli.auth.real_chrome.get_settings") as mock_settings,
            patch("gflow_cli.auth.ego_browser.is_ego_available", return_value=True),
            patch("gflow_cli.auth.ego_browser.resolved_ego_binary", return_value="/fake/ego"),
            patch("gflow_cli.auth.strategies.async_playwright", ap),
            patch(
                "gflow_cli.auth.real_chrome.verify_flow_profile",
                AsyncMock(return_value=unverified),
            ),
            patch("gflow_cli.auth.real_chrome.asyncio.sleep", AsyncMock()),
            pytest.raises(AuthMissingError),
        ):
            mock_settings.return_value.home = gflow_home
            mock_settings.return_value.browser_proxy = None
            await EgoBrowserStrategy().login(profile_dir, headless=False)

        assert not (profile_dir / ".gflow_browser_strategy").exists()

    @pytest.mark.asyncio
    async def test_subprocess_fallback_runs_ego_binary_without_cdp_port(
        self, tmp_path: Path
    ) -> None:
        gflow_home = tmp_path / "gflow_home"
        gflow_home.mkdir()
        profile_dir = gflow_home / "profile_default"
        proc = MagicMock(name="proc")
        proc.wait = AsyncMock(return_value=0)
        proc.terminate = MagicMock()
        proc.kill = MagicMock()
        verified = FlowSessionStatus(
            outcome=FlowSessionOutcome.AUTHENTICATED,
            user_email="ego@example.com",
            source="ego",
        )

        with (
            patch("gflow_cli.auth.real_chrome.get_settings") as mock_settings,
            patch("gflow_cli.auth.ego_browser.is_ego_available", return_value=False),
            patch("gflow_cli.auth.ego_browser.resolved_ego_binary", return_value="/fake/ego"),
            patch(
                "gflow_cli.auth.real_chrome.asyncio.create_subprocess_exec",
                AsyncMock(return_value=proc),
            ) as mock_exec,
            patch(
                "gflow_cli.auth.real_chrome.verify_flow_profile",
                AsyncMock(return_value=verified),
            ),
        ):
            mock_settings.return_value.home = gflow_home
            mock_settings.return_value.browser_proxy = None
            await EgoBrowserStrategy().login(profile_dir, headless=False)

        argv = mock_exec.call_args.args
        assert argv[0] == "/fake/ego"
        assert not any("--remote-debugging-port" in a for a in argv)

    @pytest.mark.asyncio
    async def test_ego_sdk_login_writes_and_rolls_back_markers(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gflow_home = tmp_path / "gflow_home"
        gflow_home.mkdir()
        profile_dir = gflow_home / "profile_default"

        page = MagicMock(name="ego_page")
        page.url = "https://flow.google.com/"
        page.goto = AsyncMock()
        page.evaluate = AsyncMock(return_value=True)
        btn = MagicMock(name="btn")
        btn.count = AsyncMock(return_value=1)
        btn.is_visible = AsyncMock(return_value=True)
        loc = MagicMock(name="locator")
        loc.first = btn
        page.locator = MagicMock(return_value=loc)

        ctx = MagicMock(name="ego_ctx")
        ctx.pages = [page]
        ctx.close = AsyncMock()
        pw = MagicMock(name="ego_pw")
        pw.open_context = AsyncMock(return_value=ctx)
        cm = MagicMock(name="ego_cm")
        cm.__aenter__ = AsyncMock(return_value=pw)
        cm.__aexit__ = AsyncMock(return_value=None)

        verified = FlowSessionStatus(
            outcome=FlowSessionOutcome.AUTHENTICATED,
            user_email="sdk@example.com",
            source="ego",
        )
        sdk_settings = Settings(home=gflow_home, browser_engine=BrowserEngine.EGO)
        monkeypatch.setattr("gflow_cli.auth.ego_browser.get_settings", lambda: sdk_settings)
        monkeypatch.setattr("gflow_cli.auth.real_chrome.get_settings", lambda: sdk_settings)
        monkeypatch.setattr("gflow_cli.auth.ego_browser.is_ego_cli_available", lambda: True)
        monkeypatch.setattr("gflow_cli.api._ego_engine.async_ego_playwright", lambda: cm)
        monkeypatch.setattr(
            "gflow_cli.auth.real_chrome.verify_flow_profile",
            AsyncMock(return_value=verified),
        )
        monkeypatch.setattr(
            "gflow_cli.auth.strategies.async_playwright",
            MagicMock(side_effect=AssertionError("must not call Playwright in ego-sdk mode")),
        )

        await EgoBrowserStrategy().login(profile_dir, headless=False)
        ctx.close.assert_awaited_once()
        assert (profile_dir / ".gflow_browser_strategy").read_text(encoding="utf-8") == "ego-sdk"
        assert (profile_dir / ".gflow_ego_session").read_text(encoding="utf-8") == "1"
        assert (profile_dir / ".gflow_account").read_text(encoding="utf-8") == "sdk@example.com"

        # Unverified login must roll back both speculative markers.
        profile_bad = gflow_home / "profile_bad"
        unverified = FlowSessionStatus(
            outcome=FlowSessionOutcome.NO_SESSION,
            user_email=None,
            source="ego",
        )
        monkeypatch.setattr(
            "gflow_cli.auth.real_chrome.verify_flow_profile",
            AsyncMock(return_value=unverified),
        )
        with pytest.raises(AuthMissingError):
            await EgoBrowserStrategy().login(profile_bad, headless=False)
        assert not (profile_bad / ".gflow_browser_strategy").exists()
        assert not (profile_bad / ".gflow_ego_session").exists()


class TestEgoRuntimeCallSites:
    def test_client_kwargs_and_missing_ego_guard(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / ".gflow_browser_strategy").write_text("ego", encoding="utf-8")
        monkeypatch.setattr(bm, "resolved_ego_binary", lambda: "/fake/ego")
        client = FlowApiClient(profile_dir=tmp_path, headless=True)
        kwargs = client._persistent_context_kwargs()  # noqa: SLF001
        assert kwargs["channel"] is None
        assert kwargs["executable_path"] == "/fake/ego"

        monkeypatch.setattr(sys, "platform", "darwin")
        client._log_and_guard_launch(kwargs)  # noqa: SLF001

        with pytest.raises(ConfigurationError, match="ego"):
            client._log_and_guard_launch({"channel": None})  # noqa: SLF001

        monkeypatch.setattr(sys, "platform", "win32")
        with capture_logs() as logs:
            client._log_and_guard_launch({"channel": None})  # noqa: SLF001
        assert any(e["event"] == "client.ego_strategy_downgraded" for e in logs)

    @pytest.mark.asyncio
    async def test_cookies_playwright_and_snapshot_for_ego(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        profile = tmp_path / "profile"
        profile.mkdir()
        (profile / ".gflow_browser_strategy").write_text("ego", encoding="utf-8")
        ap, pw, _ctx = _mock_playwright_cm()
        monkeypatch.setattr("gflow_cli.auth.strategies.async_playwright", ap)
        monkeypatch.setattr(bm, "resolved_ego_binary", lambda: "/fake/ego")
        monkeypatch.setattr(cookies_mod, "_SKIP_DIRECT_READ", False)
        monkeypatch.setattr(
            cookies_mod,
            "_get_chrome_cookies3",
            MagicMock(side_effect=AssertionError("must not call browser_cookie3 for ego")),
        )

        snap = await cookies_mod.get_chrome_cookie_snapshot(profile)
        assert snap.google_session is True
        launch_kw = pw.chromium.launch_persistent_context.call_args.kwargs
        assert launch_kw["executable_path"] == "/fake/ego"
        assert launch_kw["channel"] is None

    @pytest.mark.asyncio
    async def test_renew_verification_and_ui_automation_use_ego(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / ".gflow_browser_strategy").write_text("ego", encoding="utf-8")
        monkeypatch.setattr(bm, "resolved_ego_binary", lambda: "/fake/ego")

        # 1. renew_profile
        ap1, pw1, _ = _mock_playwright_cm()
        monkeypatch.setattr("gflow_cli.auth.strategies.async_playwright", ap1)
        monkeypatch.setattr(
            renew_mod,
            "verify_flow_profile",
            AsyncMock(
                return_value=FlowSessionStatus(
                    outcome=FlowSessionOutcome.AUTHENTICATED,
                    user_email="ego@example.com",
                    source="ego",
                )
            ),
        )
        await renew_mod.renew_profile(tmp_path)
        assert (
            pw1.chromium.launch_persistent_context.call_args.kwargs["executable_path"]
            == "/fake/ego"
        )

        # 2. migrated fallback verification
        ap2, pw2, ctx2 = _mock_playwright_cm()
        ctx2.cookies = AsyncMock(
            return_value=[
                {"name": "SAPISID", "value": "x", "domain": ".google.com"},
                {"name": "__Secure-OSID", "value": "y", "domain": "flow.google.com"},
            ]
        )
        ctx2.request.get = AsyncMock(
            return_value=MagicMock(
                url="https://myaccount.google.com/",
                text=AsyncMock(return_value="ego@example.com"),
            )
        )
        monkeypatch.setattr("gflow_cli.auth.strategies.async_playwright", ap2)
        await _verify_migrated_host_fallback(tmp_path, "ego")
        assert (
            pw2.chromium.launch_persistent_context.call_args.kwargs["executable_path"]
            == "/fake/ego"
        )

        # 3. UiAutomationTransport
        ap3, pw3, _ = _mock_playwright_cm()
        monkeypatch.setattr("gflow_cli.api.transports.ui_automation.async_playwright", ap3)
        transport = UiAutomationTransport()
        try:
            await transport.setup(profile_dir=tmp_path)
            assert (
                pw3.chromium.launch_persistent_context.call_args.kwargs["executable_path"]
                == "/fake/ego"
            )
        finally:
            await transport.teardown()


class TestCliConfigAndDoctorForEgo:
    def test_settings_and_env_default_browser_ego(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GFLOW_CLI_HOME", str(tmp_path))
        monkeypatch.delenv("GFLOW_CLI_AUTH_BROWSER", raising=False)
        monkeypatch.delenv("GFLOW_CLI_EGO_BINARY", raising=False)
        (tmp_path / ".env").write_text(
            "GFLOW_CLI_AUTH_BROWSER=ego\nGFLOW_CLI_EGO_BINARY=/fake/ego\n",
            encoding="utf-8",
        )
        reset_settings()
        try:
            s = Settings()
            assert s.auth_browser == "ego"
            assert s.ego_binary == Path("/fake/ego")
        finally:
            reset_settings()

    def test_cli_auth_login_uses_env_default_ego(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GFLOW_CLI_HOME", str(tmp_path))
        monkeypatch.delenv("GFLOW_CLI_AUTH_BROWSER", raising=False)
        (tmp_path / ".env").write_text("GFLOW_CLI_AUTH_BROWSER=ego\n", encoding="utf-8")
        reset_settings()
        called: list[tuple[str, str]] = []

        async def _fake_login(name: str = "default", browser: str = "auto", **_k: object) -> Path:
            called.append((name, browser))
            return tmp_path / f"profile_{name}"

        monkeypatch.setattr("gflow_cli.auth.login", _fake_login)
        try:
            res = CliRunner().invoke(main, ["auth", "login", "--profile", "default"])
            assert res.exit_code == 0, res.output
            assert "Launching Ego browser..." in res.output
            assert called == [("default", "ego")]
        finally:
            reset_settings()

    def test_doctor_browsers_missing_passes_for_ego(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(bm, "installed_chromium_version", lambda: None)
        monkeypatch.setattr(bm, "is_ego_available", lambda: True)
        assert _check_browsers_missing(Settings(auth_browser="ego")) == []

        monkeypatch.setattr(bm, "is_ego_available", lambda: False)
        monkeypatch.setattr(bm, "is_ego_cli_available", lambda: True)
        assert _check_browsers_missing(Settings(browser_engine=BrowserEngine.EGO)) == []

    @pytest.mark.asyncio
    async def test_auth_status_factory_verify_and_renew_for_ego_sdk(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GFLOW_CLI_HOME", str(tmp_path))
        monkeypatch.setenv("GFLOW_CLI_BROWSER_ENGINE", "ego")
        reset_settings()
        try:
            pdir = tmp_path / "profile_default"
            pdir.mkdir()
            (pdir / ".gflow_browser_strategy").write_text("ego-sdk", encoding="utf-8")
            (pdir / ".gflow_ego_session").write_text("1", encoding="utf-8")

            s = auth_status("default")
            assert s["exists"] is True
            assert s["cookies_present"] is True

            monkeypatch.setattr(bm, "is_ego_cli_available", lambda: True)
            assert isinstance(AuthStrategyFactory().create("auto"), EgoBrowserStrategy)

            expected_status = FlowSessionStatus(
                outcome=FlowSessionOutcome.AUTHENTICATED,
                user_email="sdk@example.com",
                source="status",
            )
            mock_verify_sdk = AsyncMock(return_value=expected_status)
            monkeypatch.setattr(verification_mod, "verify_ego_sdk_session", mock_verify_sdk)
            actual = await verification_mod.verify_flow_profile(pdir, source="status")
            assert actual == expected_status
            mock_verify_sdk.assert_awaited_once_with(pdir, source="status")

            monkeypatch.setattr(
                renew_mod,
                "_visit_flow_in_ego_sdk",
                AsyncMock(return_value=("app", False)),
            )
            monkeypatch.setattr(
                renew_mod,
                "verify_flow_profile",
                AsyncMock(return_value=expected_status),
            )
            renewed = await renew_mod.renew_profile(pdir)
            assert renewed.renewed is True
            assert renewed.landing == "app"
        finally:
            reset_settings()
