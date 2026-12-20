# SPDX-FileCopyrightText: © 2026 Tyler Nivin
# SPDX-License-Identifier: MIT

"""Tests for `src/dotfiles_install/mise_setup.py`."""

from __future__ import annotations

import io
import os
import subprocess
from typing import TYPE_CHECKING

from rich.console import Console

from dotfiles_install import commands, mise_setup
from dotfiles_install.context import InstallContext
from dotfiles_install.ui import UI

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _ctx() -> InstallContext:
    return InstallContext(ui=UI(Console(file=io.StringIO())))


def test_install_mise_tools_skips_when_mise_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing mise emits a warning and does not invoke subprocesses."""
    monkeypatch.setattr(commands, "which", lambda _name: None)
    called: list[list[str]] = []
    monkeypatch.setattr(commands, "run", lambda argv, **_k: called.append(list(argv)))
    ctx = _ctx()

    mise_setup.install_mise_tools(ctx)

    assert called == []
    assert any("skipping mise tool install" in w for w in ctx.ui.warnings)


def test_install_mise_tools_runs_and_prepends_shims(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Happy path runs `mise install --yes` and prepends shims to PATH once."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setattr(
        commands,
        "which",
        lambda name: "/opt/homebrew/bin/mise" if name == "mise" else None,
    )
    calls: list[list[str]] = []

    def _run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(commands, "run", _run)
    ctx = _ctx()

    mise_setup.install_mise_tools(ctx)
    mise_setup.install_mise_tools(ctx)

    assert calls == [
        ["mise", "-C", str(tmp_path), "install", "--yes"],
        ["mise", "-C", str(tmp_path), "install", "--yes"],
    ]
    expected_shims = str(tmp_path / ".local" / "share" / "mise" / "shims")
    parts = os.environ["PATH"].split(os.pathsep)
    assert parts[0] == expected_shims
    assert parts.count(expected_shims) == 1
    assert ctx.ui.warnings == []


def test_install_mise_tools_warns_on_failure_and_exposes_shims(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Network failure retries and warns (non-fatal), still exposing shims on PATH."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setattr(commands, "which", lambda _name: "/opt/homebrew/bin/mise")
    monkeypatch.setattr(
        commands,
        "retry",
        lambda _label, _attempts, _fn, **_kwargs: False,
    )
    ctx = _ctx()

    mise_setup.install_mise_tools(ctx)

    assert any("mise install failed" in w for w in ctx.ui.warnings)
    assert os.environ["PATH"].startswith(str(tmp_path / "xdg" / "mise" / "shims"))


def test_ensure_mise_shims_reprepends_ahead_of_versioned_installs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An existing shims entry later in PATH (e.g. activated mise shell) moves to index 0."""
    shims = str(tmp_path / ".local" / "share" / "mise" / "shims")
    versioned = str(tmp_path / ".local" / "share" / "mise" / "installs" / "ripgrep" / "16.0.0")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("PATH", f"{versioned}{os.pathsep}{shims}{os.pathsep}/usr/bin")

    mise_setup._ensure_mise_shims_on_path()

    parts = os.environ["PATH"].split(os.pathsep)
    assert parts[0] == shims
    assert parts.count(shims) == 1
