"""EgoBrowserStrategy — Google Flow sign-in driven through Ego browser (ego lite)."""

from __future__ import annotations

from gflow_cli.browser_manager import is_ego_available, resolved_ego_binary
from gflow_cli.errors import ConfigurationError

from .real_chrome import RealChromeStrategy


class EgoBrowserStrategy(RealChromeStrategy):
    """Login strategy driving Ego browser (``ego lite``) via Playwright ``executable_path``."""

    name = "ego"
    _display_name = "Ego browser"
    _short_name = "Ego"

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
