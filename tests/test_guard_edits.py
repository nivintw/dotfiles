# SPDX-FileCopyrightText: © 2026 Tyler Nivin
# SPDX-License-Identifier: MIT

"""Unit tests for the global multi-harness PreToolUse edit guard."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from conftest import REPO

if TYPE_CHECKING:
    from pathlib import Path
    from types import ModuleType

SCRIPT = REPO / "home" / ".agents" / "hooks" / "guard_edits.py"


def _load_guard() -> ModuleType:
    # Avoid writing home/.agents/hooks/__pycache__ inside the stowed home/ tree during tests.
    prev = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location("guard_edits", SCRIPT)
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = prev


guard = _load_guard()


def _init_repo(tmp_path: Path, *, worktree: bool = False) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    if worktree:
        (repo / ".git").write_text("gitdir: /tmp/fake-main/.git/worktrees/wt\n", encoding="utf-8")
    else:
        (repo / ".git").mkdir()
    return repo


def _agy_write(path: Path, content: str, *, append: bool = False) -> dict[str, object]:
    return {
        "toolCall": {
            "name": "write_file",
            "args": {"Path": str(path), "Content": content, "Append": append},
        }
    }


def _agy_edit(
    path: Path,
    *,
    target: str | None = None,
    replacement: str | None = None,
    edits: list[dict[str, str]] | None = None,
) -> dict[str, object]:
    args: dict[str, object] = {"Path": str(path)}
    if edits is not None:
        args["Edits"] = edits
    else:
        args["Target"] = target
        args["Replacement"] = replacement
    return {"toolCall": {"name": "edit_file", "args": args}}


def _claude_write(path: Path, content: str) -> dict[str, object]:
    return {"tool_name": "Write", "tool_input": {"file_path": str(path), "content": content}}


def _claude_edit(
    path: Path,
    old: str,
    new: str,
    *,
    replace_all: bool = False,
) -> dict[str, object]:
    return {
        "tool_name": "Edit",
        "tool_input": {
            "file_path": str(path),
            "old_string": old,
            "new_string": new,
            "replace_all": replace_all,
        },
    }


def _claude_multiedit(path: Path, edits: list[dict[str, object]]) -> dict[str, object]:
    return {"tool_name": "MultiEdit", "tool_input": {"file_path": str(path), "edits": edits}}


# ── Managed root files ───────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "rel_path",
    ["uv.lock", "mise.lock", "CHANGELOG.md", ".copier-answers.yml", "LICENSES/MIT.txt"],
)
def test_blocks_managed_root_files_for_both_harnesses(tmp_path: Path, rel_path: str) -> None:
    """Managed root files and LICENSES/** are blocked for both Antigravity and Claude Code."""
    repo = _init_repo(tmp_path, worktree=True)
    # CHANGELOG.md is only release-please-owned when a manifest exists.
    (repo / ".release-please-manifest.json").write_text('{"." : "1.0.0"}\n', encoding="utf-8")
    target = repo / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)

    agy_action, agy_msg = guard.decide(_agy_write(target, "edited\n"))
    claude_action, claude_msg = guard.decide(_claude_write(target, "edited\n"))

    assert agy_action == "deny"
    assert "Blocked:" in agy_msg
    assert claude_action == "deny"
    assert "Blocked:" in claude_msg


def test_allows_changelog_without_release_please_manifest(tmp_path: Path) -> None:
    """Hand-maintained CHANGELOG.md in repos without release-please is allowed."""
    repo = _init_repo(tmp_path)
    assert guard.decide(_agy_write(repo / "CHANGELOG.md", "# Changelog\n")) == ("allow", "")


def test_allows_nested_changelog_and_files_outside_git(tmp_path: Path) -> None:
    """Non-root docs/CHANGELOG.md and files outside any git repo are allowed."""
    repo = _init_repo(tmp_path)
    nested = repo / "docs" / "CHANGELOG.md"
    nested.parent.mkdir(parents=True)
    assert guard.decide(_agy_write(nested, "# Notes\n")) == ("allow", "")

    outside = tmp_path / "uv.lock"
    assert guard.decide(_claude_write(outside, "version = 1\n")) == ("allow", "")


# ── Release-please version guard ─────────────────────────────────────────────────────────────


def test_blocks_manifest_version_change_at_root_and_allows_identical(tmp_path: Path) -> None:
    """Root .release-please-manifest.json blocks bumps and allows identical rewrites."""
    repo = _init_repo(tmp_path)
    manifest = repo / ".release-please-manifest.json"
    manifest.write_text('{"." : "1.2.3"}\n', encoding="utf-8")

    action, msg = guard.decide(_agy_write(manifest, '{"." : "1.2.4"}\n'))
    assert action == "deny"
    assert "release-please" in msg

    assert guard.decide(_claude_write(manifest, '{"." : "1.2.3"}\n')) == ("allow", "")


def test_blocks_pyproject_version_drift_via_tomllib_and_dot_config_fallback(tmp_path: Path) -> None:
    """Detects pyproject.toml version drift via tomllib, including .config/ manifest fallback."""
    repo = _init_repo(tmp_path, worktree=True)
    cfg = repo / ".config"
    cfg.mkdir()
    (cfg / ".release-please-manifest.json").write_text('{"." : "2.0.0"}\n', encoding="utf-8")
    (cfg / "release-please-config.json").write_text(
        json.dumps({"packages": {".": {"extra-files": [{"path": "pyproject.toml"}]}}}),
        encoding="utf-8",
    )
    pyproject = repo / "pyproject.toml"
    pyproject.write_text('[project]\nname = "demo"\nversion = "2.0.0"\n', encoding="utf-8")

    # Multi-edit bumping version via Antigravity Edits list → denied.
    action, msg = guard.decide(
        _agy_edit(
            pyproject,
            edits=[{"Target": 'version = "2.0.0"', "Replacement": 'version = "2.1.0"'}],
        )
    )
    assert action == "deny"
    assert "2.1.0" in msg
    assert "2.0.0" in msg

    # Changing unrelated field (keeping version 2.0.0) → allowed.
    ok_action, _ = guard.decide(_claude_edit(pyproject, 'name = "demo"', 'name = "demo2"'))
    assert ok_action == "allow"


def test_blocks_galaxy_yml_version_drift(tmp_path: Path) -> None:
    """Detects galaxy.yml version drift when declared in release-please extra-files."""
    repo = _init_repo(tmp_path)
    (repo / ".release-please-manifest.json").write_text('{"." : "0.4.0"}\n', encoding="utf-8")
    (repo / "release-please-config.json").write_text(
        json.dumps({"packages": {".": {"extra-files": ["galaxy.yml"]}}}),
        encoding="utf-8",
    )
    galaxy = repo / "galaxy.yml"
    galaxy.write_text("namespace: acme\nversion: 0.4.0\n", encoding="utf-8")

    action, msg = guard.decide(
        _claude_multiedit(galaxy, [{"old_string": "0.4.0", "new_string": "0.5.0"}])
    )
    assert action == "deny"
    assert "0.5.0" in msg


# ── Duplicate tool config in pyproject.toml ──────────────────────────────────────────────────


def test_blocks_duplicate_tool_table_when_standalone_root_config_exists(tmp_path: Path) -> None:
    """Blocks [tool.typos] in pyproject.toml only when typos.toml exists at repo root."""
    repo = _init_repo(tmp_path)
    pyproject = repo / "pyproject.toml"
    pyproject.write_text('[project]\nname = "x"\n', encoding="utf-8")

    # No typos.toml yet → allowed (external OSS repo with zero false positives).
    assert guard.decide(_agy_write(pyproject, "\n[tool.typos]\n", append=True)) == ("allow", "")

    # Standalone typos.toml exists → denied.
    (repo / "typos.toml").write_text("[default]\n", encoding="utf-8")
    action, msg = guard.decide(_agy_write(pyproject, "\n[tool.typos]\n", append=True))
    assert action == "deny"
    assert "typos.toml" in msg


def test_blocks_duplicate_tool_table_in_dot_config_and_allows_untouched_preexisting(
    tmp_path: Path,
) -> None:
    """Checks .config/ standalone configs (incl. yamllint.yaml) and ignores untouched tables."""
    repo = _init_repo(tmp_path)
    cfg = repo / ".config"
    cfg.mkdir()
    (cfg / "yamllint.yaml").write_text("extends: default\n", encoding="utf-8")
    (repo / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    pyproject = repo / "pyproject.toml"
    # Pre-existing [tool.pytest] stays untouched while editing [project] → allowed.
    pyproject.write_text(
        '[project]\nname = "x"\n\n[tool.pytest]\nminversion = "8.0"\n',
        encoding="utf-8",
    )
    assert guard.decide(_claude_edit(pyproject, 'name = "x"', 'name = "y"')) == ("allow", "")

    # Adding [tool.yamllint] when .config/yamllint.yaml exists → denied.
    action, msg = guard.decide(_agy_write(pyproject, "\n[tool.yamllint]\n", append=True))
    assert action == "deny"
    assert ".config/yamllint.yaml" in msg


def test_blocks_invalid_json_manifest_and_lexical_symlink_escape(tmp_path: Path) -> None:
    """Prevents 2-step invalid-JSON manifest bypass and symlinked uv.lock bypass."""
    repo = _init_repo(tmp_path)
    manifest = repo / ".release-please-manifest.json"
    manifest.write_text('{"." : "1.0.0"}\n', encoding="utf-8")

    # Step 1 invalid JSON must be denied (never allowed to corrupt manifest).
    action, _ = guard.decide(_agy_write(manifest, '{".": "2.0.0",}\n'))
    assert action == "deny"

    # Symlink inside repo pointing outside repo still blocked as managed root file.
    external = tmp_path / "external.lock"
    external.write_text("x\n", encoding="utf-8")
    link = repo / "uv.lock"
    link.symlink_to(external)
    link_action, _ = guard.decide(_claude_write(link, "y\n"))
    assert link_action == "deny"


def test_multipackage_carrier_version_removal_empty_old_string_and_warn_fallthrough(
    tmp_path: Path,
) -> None:
    """Covers per-package canonicals, version removal deny, empty old_string, and warn+deny."""
    repo = _init_repo(tmp_path)
    (repo / ".release-please-manifest.json").write_text(
        json.dumps({".": "1.0.0", "packages/widget": "2.0.0"}),
        encoding="utf-8",
    )
    (repo / "release-please-config.json").write_text(
        json.dumps(
            {
                "packages": {
                    ".": {"extra-files": ["pyproject.toml"]},
                    "packages/widget": {"extra-files": ["pyproject.toml"]},
                }
            }
        ),
        encoding="utf-8",
    )
    widget_py = repo / "packages" / "widget" / "pyproject.toml"
    widget_py.parent.mkdir(parents=True)
    widget_py.write_text('[project]\nname = "w"\nversion = "2.0.0"\n', encoding="utf-8")

    # Editing widget while keeping its own 2.0.0 version → allowed (not compared against "." 1.0.0).
    assert guard.decide(_claude_edit(widget_py, 'name = "w"', 'name = "widget"')) == ("allow", "")

    # Editing root pyproject.toml while keeping "." 1.0.0 → allowed (widget doesn't alias root).
    root_py = repo / "pyproject.toml"
    root_py.write_text('[project]\nname = "root"\nversion = "1.0.0"\n', encoding="utf-8")
    assert guard.decide(_claude_edit(root_py, 'name = "root"', 'name = "root2"')) == ("allow", "")

    # Removing static version from a managed carrier → denied.
    rem_action, _ = guard.decide(
        _claude_edit(widget_py, 'version = "2.0.0"', 'dynamic = ["version"]')
    )
    assert rem_action == "deny"

    # Claude Edit creating a new pyproject.toml with empty old_string still trips duplicate guard.
    (repo / "ruff.toml").write_text("line-length = 100\n", encoding="utf-8")
    root_py.unlink()
    dup_action, _ = guard.decide(
        _claude_edit(root_py, "", '[project]\nversion = "1.0.0"\n[tool.ruff]\n')
    )
    assert dup_action == "deny"

    # Malformed manifest (warn_allow) still runs duplicate-config check and denies.
    (repo / ".release-please-manifest.json").write_text("{bad json", encoding="utf-8")
    root_py.write_text('[project]\nversion = "1.0.0"\n', encoding="utf-8")
    warn_dup_action, _ = guard.decide(_agy_write(root_py, "\n[tool.ruff]\n", append=True))
    assert warn_dup_action == "deny"


# ── Subprocess CLI I/O contract ──────────────────────────────────────────────────────────────


def test_cli_emits_harness_specific_json_on_stdout(tmp_path: Path) -> None:
    """Running the script over stdin/stdout emits the right JSON contract per harness."""
    repo = _init_repo(tmp_path)
    lock = repo / "uv.lock"

    agy_proc = subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=json.dumps(_agy_write(lock, "x")),
        capture_output=True,
        text=True,
        check=True,
    )
    agy_out = json.loads(agy_proc.stdout)
    assert agy_out["decision"] == "deny"
    assert "uv.lock" in agy_out["reason"]

    claude_proc = subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=json.dumps(_claude_write(lock, "x")),
        capture_output=True,
        text=True,
        check=True,
    )
    claude_out = json.loads(claude_proc.stdout)
    assert claude_out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "uv.lock" in claude_out["hookSpecificOutput"]["permissionDecisionReason"]
