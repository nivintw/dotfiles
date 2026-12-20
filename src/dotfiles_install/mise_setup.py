# SPDX-FileCopyrightText: © 2026 Tyler Nivin
# SPDX-License-Identifier: MIT

"""Mise config adoption and post-stow tool installation.

Provides :func:`mise_config_migrate` for phase 3 (adopting a pre-existing real
``~/.config/mise/config.toml`` into ``~/.config/mise/config.local.toml`` before stow links
the tracked baseline) and :func:`install_mise_tools` for phase 6 (running
``mise install --yes`` and prepending ``~/.local/share/mise/shims`` to the installer's
``PATH`` so downstream phases resolve stable shim paths rather than versioned install
directories).
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from dotfiles_install import commands
from dotfiles_install.gitconfig_migrate import next_backup_path

if TYPE_CHECKING:
    from dotfiles_install.context import InstallContext

_RETRY_ATTEMPTS = 3


def mise_config_migrate(target: Path, overlay: Path, baseline: Path) -> str:
    """Adopt a pre-existing real ``target`` mise config into ``overlay``.

    Mirrors :func:`~dotfiles_install.gitconfig_migrate.gitconfig_migrate`:

    - Strict no-op (returns ``""``) when ``target`` is absent, a symlink, reached through a
      folded parent symlink into ``baseline`` (#153), or when ``baseline`` is absent.
    - Removes ``target`` when byte-identical to ``baseline``.
    - Otherwise copies ``target`` into ``overlay`` (``~/.config/mise/config.local.toml``,
      which mise loads automatically after ``config.toml``) and moves ``target`` aside to a
      non-clobbering ``*.pre-stow.bak`` backup.

    Because TOML rejects duplicate table headers (e.g. two ``[tools]`` or ``[settings]``
    sections), appending is only allowed when ``overlay`` does not exist yet or contains no
    active TOML keys (e.g. the comment-only template seeded by :mod:`overlays`). If
    ``overlay`` already has active keys or invalid TOML, raises ``OSError`` *before* moving
    ``target`` so neither file is corrupted or lost.
    """
    if target.is_symlink() or not target.is_file() or not baseline.is_file():
        return ""
    if target.resolve() == baseline.resolve():
        return ""
    raw = target.read_bytes()
    if raw == baseline.read_bytes():
        target.unlink()
        return f"removed {target} (identical to the repo baseline)"

    existing = _read_comment_only_overlay(overlay, target)
    backup = next_backup_path(target)
    migrated = raw.decode("utf-8", errors="surrogateescape")
    _write_migrated_overlay(overlay, existing, target, backup, migrated)
    target.rename(backup)
    return f"backed up {target} -> {backup} and migrated its contents into {overlay}"


def _read_comment_only_overlay(overlay: Path, target: Path) -> str | None:
    """Return existing overlay text if empty/comment-only, ``None`` if absent, else raise.

    Raises ``OSError`` if ``overlay`` is a directory, dangling symlink, invalid TOML, or
    already defines active TOML keys (where appending would risk duplicate table headers).
    """
    if overlay.is_dir():
        msg = f"{overlay} is a directory"
        raise OSError(msg)
    if overlay.is_symlink() and not overlay.exists():
        msg = f"{overlay} is a dangling symlink"
        raise OSError(msg)
    if not overlay.exists():
        return None
    try:
        text = overlay.read_text(encoding="utf-8")
        parsed = tomllib.loads(text)
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        msg = f"{overlay} isn't valid TOML; merge {target} into it manually"
        raise OSError(msg) from exc
    if parsed:
        msg = (
            f"{overlay} already has active settings; merge {target} into it manually and "
            f"remove {target}"
        )
        raise OSError(msg)
    return text


def _write_migrated_overlay(
    overlay: Path,
    existing: str | None,
    target: Path,
    backup: Path,
    migrated: str,
) -> None:
    """Write or append ``migrated`` to ``overlay`` under a provenance banner."""
    overlay.parent.mkdir(parents=True, exist_ok=True)
    banner = f"# --- migrated from {target} by install.sh (see {backup}) ---\n"
    body = migrated if migrated.endswith("\n") else f"{migrated}\n"
    if existing is None:
        with overlay.open("w", encoding="utf-8", errors="surrogateescape") as handle:
            handle.write(f"{banner}{body}")
        return
    sep = "" if not existing or existing.endswith("\n") else "\n"
    leading = "\n" if existing.strip() else ""
    with overlay.open("a", encoding="utf-8", errors="surrogateescape") as handle:
        handle.write(f"{sep}{leading}{banner}{body}")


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
