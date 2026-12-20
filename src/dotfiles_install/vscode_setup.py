# SPDX-FileCopyrightText: © 2026 Tyler Nivin
# SPDX-License-Identifier: MIT

"""Phase 17: generate VS Code's user settings.json (macOS) from baseline ⊕ overlay.

Reuses the same baseline ⊕ machine-local overlay engine (:mod:`dotfiles_install.settings_merge`)
that Claude Code's user settings already use — VS Code's settings.json is no longer a stowed
static file, so the one genuinely per-machine value it carried (an absolute path to ``rg``,
needed because VS Code's bundled ripgrep keeps moving between releases and the todo-tree
extension's lookup doesn't track it) never lands in the tracked baseline.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from dotfiles_install import commands
from dotfiles_install.layout import DOTFILES, config_dir
from dotfiles_install.settings_merge import SettingsSpec, generate_settings

if TYPE_CHECKING:
    from dotfiles_install.context import InstallContext
    from dotfiles_install.settings_merge import JSONValue

_RIPGREP_KEY = "todo-tree.ripgrep.ripgrep"
_LEGACY_BREW_RG_PATHS = frozenset(
    {
        "/opt/homebrew/bin/rg",
        "/usr/local/bin/rg",
        "/home/linuxbrew/.linuxbrew/bin/rg",
    }
)


def _prune_stale_brew_ripgrep(path: Path, live_rg: str) -> None:
    """Drop an auto-seeded Homebrew ``rg`` path from a JSON settings file once that binary is gone.

    Applied to both the overlay and the live VS Code ``settings.json`` so ``generate_settings``
    does not fold a deleted Homebrew path from the live file right back into the overlay.
    Intentional custom overrides and still-existing Homebrew binaries are preserved untouched.
    """
    if not path.is_file():
        return
    try:
        data = json.loads(commands.read_text_or_empty(path))
    except json.JSONDecodeError:
        return
    if not isinstance(data, dict):
        return
    recorded = data.get(_RIPGREP_KEY)
    if (
        isinstance(recorded, str)
        and recorded != live_rg
        and recorded in _LEGACY_BREW_RG_PATHS
        and not Path(recorded).exists()
    ):
        del data[_RIPGREP_KEY]
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _ripgrep_overlay_addition(ctx: InstallContext) -> dict[str, JSONValue]:
    """Resolve this machine's ``rg`` (normally the mise shim) as an overlay addition, or ``{}``.

    Empty when ``rg`` isn't on PATH — warned, since the merged output then omits the setting
    and todo-tree falls back to its own broken bundled-ripgrep lookup. Never touches the overlay
    file itself: :func:`generate_settings` seeds this in (if the key isn't already present) and
    does the one read + one atomic write.
    """
    rg = commands.which("rg")
    if rg is None:
        ctx.ui.warn(
            "rg not found on PATH — todo-tree's ripgrep lookup will likely fail (expected "
            "ripgrep from mise; re-run `mise install` or check PATH)",
        )
        return {}
    return {_RIPGREP_KEY: rg}


def write_vscode_settings(ctx: InstallContext) -> None:
    """Phase 19: generate VS Code's user settings.json from the baseline ⊕ machine-local overlay."""
    overlay_path = config_dir() / "vscode_settings.local.json"
    output_path = Path.home() / "Library/Application Support/Code/User/settings.json"
    extra = _ripgrep_overlay_addition(ctx)
    live_rg = extra.get(_RIPGREP_KEY)
    if isinstance(live_rg, str):
        _prune_stale_brew_ripgrep(overlay_path, live_rg)
        _prune_stale_brew_ripgrep(output_path, live_rg)
    generate_settings(
        ctx,
        SettingsSpec(
            baseline_path=DOTFILES / "vscode_settings.json",
            overlay_path=overlay_path,
            output_path=output_path,
            label="VS Code settings",
        ),
        extra_overlay=extra,
    )
