# SPDX-FileCopyrightText: © 2026 Tyler Nivin
# SPDX-License-Identifier: MIT

"""Post-stow mise setup: install version-pinned runtimes and standalone CLIs.

Runs after ``stow`` (so ``~/.config/mise/config.toml`` is in place) and before downstream
phases that consume mise-managed binaries (``import_atuin_history`` and VS Code's ``rg``
lookup). Prepends ``~/.local/share/mise/shims`` to the installer's ``PATH`` so downstream
phases resolve stable shim paths rather than versioned install directories.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from dotfiles_install import commands

if TYPE_CHECKING:
    from dotfiles_install.context import InstallContext

_RETRY_ATTEMPTS = 3


def mise_shims_dir() -> Path:
    """Return the mise shims directory for the current user."""
    data_home = os.environ.get("XDG_DATA_HOME")
    base = Path(data_home) if data_home else Path.home() / ".local" / "share"
    return base / "mise" / "shims"


def _ensure_mise_shims_on_path() -> None:
    """Prepend mise's shims directory to index 0 of ``os.environ['PATH']``.

    Removes any existing later occurrence first so re-running ``install.sh`` from an already
    activated mise shell (where versioned install dirs sit ahead of shims) still resolves
    ``which("rg")`` to the stable shim path.
    """
    shims = str(mise_shims_dir())
    rest = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p and p != shims]
    os.environ["PATH"] = os.pathsep.join([shims, *rest])


def install_mise_tools(ctx: InstallContext) -> None:
    """Install all tools pinned in ``~/.config/mise/config.toml`` and expose shims on PATH."""
    if commands.which("mise") is None:
        ctx.ui.warn(
            "skipping mise tool install (mise not on PATH — brew bundle may have failed; "
            "re-run install.sh)",
        )
        return

    def _install() -> bool:
        # Scope to $HOME so running install.sh from a repo with its own mise.toml doesn't
        # auto-trust or install unrelated directory-local tools.
        return commands.run_ok(["mise", "-C", str(Path.home()), "install", "--yes"])

    if commands.retry("mise install", _RETRY_ATTEMPTS, _install, ui=ctx.ui):
        ctx.ui.ok("mise runtimes & CLI tools installed")
    else:
        ctx.ui.warn(
            "mise install failed (network?) — some CLI tools may be missing; "
            "re-run install.sh or `mise install` to retry",
        )
    _ensure_mise_shims_on_path()
