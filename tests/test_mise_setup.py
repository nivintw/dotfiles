# SPDX-FileCopyrightText: © 2026 Tyler Nivin
# SPDX-License-Identifier: MIT

"""Tests for `src/dotfiles_install/mise_setup.py`."""

from __future__ import annotations

import io
import os
import subprocess
import tomllib
from typing import TYPE_CHECKING

import pytest
from rich.console import Console

from dotfiles_install import commands, mise_setup
from dotfiles_install.context import InstallContext
from dotfiles_install.ui import UI

if TYPE_CHECKING:
    from pathlib import Path


def _ctx() -> InstallContext:
    return InstallContext(ui=UI(Console(file=io.StringIO())))


def _migrate_paths(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Return (target, overlay, baseline) with a realistic mise baseline written."""
    baseline = tmp_path / "repo" / "home" / ".config" / "mise" / "config.toml"
    baseline.parent.mkdir(parents=True)
    baseline.write_text(
        '[settings]\npython.uv_venv_auto = "source"\n\n[tools]\njq = "1.8.2"\n',
        encoding="utf-8",
    )
    home_mise = tmp_path / "home" / ".config" / "mise"
    home_mise.mkdir(parents=True)
    return home_mise / "config.toml", home_mise / "config.local.toml", baseline


# --- mise_config_migrate -----------------------------------------------------------------------


def test_mise_config_migrate_noop_when_absent(tmp_path: Path) -> None:
    """An absent ~/.config/mise/config.toml is a strict no-op."""
    target, overlay, baseline = _migrate_paths(tmp_path)
    assert mise_setup.mise_config_migrate(target, overlay, baseline) == ""
    assert not overlay.exists()


def test_mise_config_migrate_noop_when_symlink(tmp_path: Path) -> None:
    """A symlinked ~/.config/mise/config.toml (already stowed) is untouched."""
    target, overlay, baseline = _migrate_paths(tmp_path)
    target.symlink_to(baseline)
    assert mise_setup.mise_config_migrate(target, overlay, baseline) == ""
    assert target.is_symlink()
    assert not overlay.exists()


def test_mise_config_migrate_noop_through_folded_parent(tmp_path: Path) -> None:
    """A config reached via a folded ~/.config/mise symlink into the repo is untouched (#153)."""
    baseline = tmp_path / "repo" / "home" / ".config" / "mise" / "config.toml"
    baseline.parent.mkdir(parents=True)
    baseline.write_text('[tools]\njq = "1.8.2"\n', encoding="utf-8")
    home_cfg = tmp_path / "home" / ".config"
    home_cfg.mkdir(parents=True)
    (home_cfg / "mise").symlink_to(baseline.parent)

    target = home_cfg / "mise" / "config.toml"
    overlay = home_cfg / "mise" / "config.local.toml"
    assert mise_setup.mise_config_migrate(target, overlay, baseline) == ""
    assert baseline.is_file()
    assert not overlay.exists()


def test_mise_config_migrate_noop_when_baseline_missing(tmp_path: Path) -> None:
    """When the repo baseline doesn't exist, the user's file is left untouched."""
    target, overlay, baseline = _migrate_paths(tmp_path)
    baseline.unlink()
    target.write_text('[tools]\nterraform = "1.11.0"\n', encoding="utf-8")
    assert mise_setup.mise_config_migrate(target, overlay, baseline) == ""
    assert target.is_file()
    assert not overlay.exists()


def test_mise_config_migrate_removes_identical_file(tmp_path: Path) -> None:
    """A real config byte-identical to the baseline is unlinked without backup or overlay."""
    target, overlay, baseline = _migrate_paths(tmp_path)
    target.write_bytes(baseline.read_bytes())

    action = mise_setup.mise_config_migrate(target, overlay, baseline)

    assert "removed" in action
    assert not target.exists()
    assert not target.with_name(f"{target.name}.pre-stow.bak").exists()
    assert not overlay.exists()


def test_mise_config_migrate_adopts_differing_file_when_overlay_absent(tmp_path: Path) -> None:
    """A differing real config is copied into config.local.toml and backed up."""
    target, overlay, baseline = _migrate_paths(tmp_path)
    target.write_text('[settings]\npython.uv_venv_auto = "source"\n', encoding="utf-8")

    action = mise_setup.mise_config_migrate(target, overlay, baseline)

    backup = target.with_name(f"{target.name}.pre-stow.bak")
    assert action.startswith("backed up")
    assert not target.exists()
    assert backup.is_file()
    assert tomllib.loads(overlay.read_text(encoding="utf-8")) == {
        "settings": {"python": {"uv_venv_auto": "source"}},
    }


def test_mise_config_migrate_appends_to_comment_only_overlay(tmp_path: Path) -> None:
    """A seeded comment-only config.local.toml (no trailing newline too) accepts migration."""
    target, overlay, baseline = _migrate_paths(tmp_path)
    overlay.write_text("# Machine-local mise config (untracked).", encoding="utf-8")
    target.write_text('[tools]\nterraform = "1.11.0"', encoding="utf-8")

    action = mise_setup.mise_config_migrate(target, overlay, baseline)

    assert action.startswith("backed up")
    assert not target.exists()
    text = overlay.read_text(encoding="utf-8")
    assert "# Machine-local mise config (untracked)." in text
    assert text.endswith("\n")
    assert tomllib.loads(text) == {"tools": {"terraform": "1.11.0"}}


def test_mise_config_migrate_numbers_backups_without_clobbering(tmp_path: Path) -> None:
    """An existing .pre-stow.bak is preserved and the new backup steps to .pre-stow.bak.1."""
    target, overlay, baseline = _migrate_paths(tmp_path)
    existing_bak = target.with_name(f"{target.name}.pre-stow.bak")
    existing_bak.write_text("# old backup\n", encoding="utf-8")
    target.write_text('[tools]\nterraform = "1.11.0"\n', encoding="utf-8")

    mise_setup.mise_config_migrate(target, overlay, baseline)

    assert existing_bak.read_text(encoding="utf-8") == "# old backup\n"
    numbered = target.with_name(f"{target.name}.pre-stow.bak.1")
    assert 'terraform = "1.11.0"' in numbered.read_text(encoding="utf-8")


def test_mise_config_migrate_refuses_when_overlay_has_active_keys(tmp_path: Path) -> None:
    """If config.local.toml already defines active keys, abort without moving target."""
    target, overlay, baseline = _migrate_paths(tmp_path)
    overlay.write_text('[tools]\nhelm = "3.17.0"\n', encoding="utf-8")
    target.write_text('[tools]\nterraform = "1.11.0"\n', encoding="utf-8")

    with pytest.raises(OSError, match="already has active settings"):
        mise_setup.mise_config_migrate(target, overlay, baseline)

    assert target.is_file()
    assert 'terraform = "1.11.0"' in target.read_text(encoding="utf-8")
    assert not target.with_name(f"{target.name}.pre-stow.bak").exists()
    assert tomllib.loads(overlay.read_text(encoding="utf-8")) == {"tools": {"helm": "3.17.0"}}


def test_mise_config_migrate_refuses_invalid_toml_overlay(tmp_path: Path) -> None:
    """If config.local.toml is invalid TOML, abort without touching target."""
    target, overlay, baseline = _migrate_paths(tmp_path)
    overlay.write_text("[tools\nbroken", encoding="utf-8")
    target.write_text('[tools]\nterraform = "1.11.0"\n', encoding="utf-8")

    with pytest.raises(OSError, match="isn't valid TOML"):
        mise_setup.mise_config_migrate(target, overlay, baseline)

    assert target.is_file()
    assert not target.with_name(f"{target.name}.pre-stow.bak").exists()


def test_mise_config_migrate_refuses_dir_or_dangling_symlink_overlay(tmp_path: Path) -> None:
    """A directory or dangling symlink at config.local.toml aborts cleanly."""
    target, overlay, baseline = _migrate_paths(tmp_path)
    target.write_text('[tools]\nterraform = "1.11.0"\n', encoding="utf-8")

    overlay.mkdir()
    with pytest.raises(OSError, match="directory"):
        mise_setup.mise_config_migrate(target, overlay, baseline)
    assert target.is_file()

    overlay.rmdir()
    overlay.symlink_to(tmp_path / "does-not-exist.toml")
    with pytest.raises(OSError, match="dangling symlink"):
        mise_setup.mise_config_migrate(target, overlay, baseline)
    assert target.is_file()


def test_mise_config_migrate_unwritable_overlay_leaves_target_intact(tmp_path: Path) -> None:
    """A write failure on config.local.toml leaves target untouched (no backup created)."""
    if os.geteuid() == 0:
        pytest.skip("root bypasses file permissions")
    target, overlay, baseline = _migrate_paths(tmp_path)
    target.write_text('[tools]\nterraform = "1.11.0"\n', encoding="utf-8")
    overlay.write_text("# comment only\n", encoding="utf-8")
    overlay.chmod(0o444)
    try:
        with pytest.raises(OSError):  # noqa: PT011
            mise_setup.mise_config_migrate(target, overlay, baseline)
    finally:
        overlay.chmod(0o644)
    assert target.is_file()
    assert not target.with_name(f"{target.name}.pre-stow.bak").exists()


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
