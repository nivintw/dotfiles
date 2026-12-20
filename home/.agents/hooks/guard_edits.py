# SPDX-FileCopyrightText: © 2026 Tyler Nivin
# SPDX-License-Identifier: MIT

# /// script
# requires-python = ">=3.11"
# ///
"""Global multi-harness PreToolUse edit-guard hook (Claude Code + Antigravity).

Auto-detects the caller's stdin payload format (Antigravity ``toolCall`` vs. Claude Code
``tool_name``), anchors every check to the edited file's nearest ``.git`` root (worktree-safe,
independent of session ``cwd``), and enforces three repo-agnostic guards in one process:

1. Managed root files — blocks hand-edits to ``uv.lock``, ``mise.lock``, ``CHANGELOG.md``,
   ``.copier-answers.yml``, and anything under ``LICENSES/``.
2. Release-please versions — when a repo carries ``.release-please-manifest.json`` (at repo
   root, falling back to ``.config/`` for pre-migration repos), blocks drifting versions in the
   manifest or any ``release-please-config.json`` ``extra-files`` carrier.
3. Duplicate tool config in ``pyproject.toml`` — blocks introducing or modifying ``[tool.<name>]``
   when that tool's standalone config file already exists at repo root (or under ``.config/``).
"""

from __future__ import annotations

import json
import os
import re
import sys
import tomllib
from pathlib import Path

# Tool-owned files and directories at the project root (matched case-insensitively).
MANAGED_ROOT_FILES = frozenset({"uv.lock", "mise.lock", "changelog.md", ".copier-answers.yml"})
MANAGED_ROOT_DIRS = frozenset({"licenses"})

_MANAGED_OWNERS: dict[str, str] = {
    "uv.lock": "uv (run `uv lock` / `uv sync`)",
    "mise.lock": "mise (run `mise lock` / `mise install`)",
    "changelog.md": "release-please (rewritten on each release)",
    ".copier-answers.yml": "copier (rewritten on `copier copy` / `copier update`)",
    "licenses": "REUSE / license tooling",
}

# Maps a `pyproject.toml` `[tool.<key>]` table name to candidate standalone config filenames
# (checked at repo root and under `.config/`).
STANDALONE_TOOL_CONFIGS: dict[str, tuple[str, ...]] = {
    "typos": ("typos.toml", "_typos.toml", ".typos.toml"),
    "rumdl": ("rumdl.toml", ".rumdl.toml"),
    "lychee": ("lychee.toml", ".lychee.toml"),
    "yamllint": (".yamllint.yaml", ".yamllint.yml", ".yamllint", "yamllint.yaml", "yamllint.yml"),
    "ruff": ("ruff.toml", ".ruff.toml"),
    "pytest": ("pytest.ini",),
}

_MANIFEST_NAME = ".release-please-manifest.json"
_CONFIG_NAME = "release-please-config.json"
_GALAXY_VERSION_RE = re.compile(r'(?m)^["\']?version["\']?\s*:\s*["\']?([^"\'\s#]+)')


def detect_harness(event: dict[str, object]) -> str:
    """Return ``'antigravity'`` when the payload carries ``toolCall``, else ``'claude'``."""
    return "antigravity" if "toolCall" in event else "claude"


def project_root(start: Path) -> Path | None:
    """Walk upward from ``start`` to the nearest directory containing a ``.git`` entry."""
    for directory in (start, *start.parents):
        if (directory / ".git").exists():
            return directory
    return None


def _as_dict(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _read_existing(file: Path) -> str:
    try:
        return file.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError:
        return ""


def _edited_path(event: dict[str, object], harness: str) -> str | None:
    if harness == "antigravity":
        args = _as_dict(_as_dict(event.get("toolCall")).get("args"))
        path = args.get("Path")
        return path if isinstance(path, str) and path else None
    tool_input = _as_dict(event.get("tool_input"))
    path = tool_input.get("file_path")
    return path if isinstance(path, str) and path else None


def _same_path(left: Path, right: Path) -> bool:
    if left.exists() and right.exists():
        try:
            return left.samefile(right)
        except OSError:
            pass
    if sys.platform in {"darwin", "win32"}:
        return str(left).casefold() == str(right).casefold()
    return left == right


def _reconstruct_antigravity(event: dict[str, object], file: Path) -> str | None:
    tool_call = _as_dict(event.get("toolCall"))
    name = tool_call.get("name")
    args = _as_dict(tool_call.get("args"))
    if name == "write_file":
        content = args.get("Content")
        if not isinstance(content, str):
            return None
        if args.get("Append"):
            return _read_existing(file) + content
        return content
    if name == "edit_file":
        text = _read_existing(file)
        edits = args.get("Edits")
        if isinstance(edits, list):
            for entry in edits:
                item = _as_dict(entry)
                target = item.get("Target")
                replacement = item.get("Replacement")
                if isinstance(target, str) and target and isinstance(replacement, str):
                    text = text.replace(target, replacement)
            return text
        target = args.get("Target")
        replacement = args.get("Replacement")
        if isinstance(target, str) and target and isinstance(replacement, str):
            return text.replace(target, replacement)
    return None


def _apply_claude_edit(text: str, entry: dict[str, object]) -> str:
    old = entry.get("old_string")
    new = entry.get("new_string")
    if not isinstance(old, str) or not isinstance(new, str):
        return text
    if not old:
        return text or new
    if entry.get("replace_all"):
        return text.replace(old, new)
    return text.replace(old, new, 1)


def _reconstruct_claude(event: dict[str, object], file: Path) -> str | None:
    tool = event.get("tool_name")
    tool_input = _as_dict(event.get("tool_input"))
    if tool == "Write":
        content = tool_input.get("content")
        return content if isinstance(content, str) else None
    if tool == "Edit":
        return _apply_claude_edit(_read_existing(file), tool_input)
    if tool == "MultiEdit":
        text = _read_existing(file)
        edits = tool_input.get("edits")
        if isinstance(edits, list):
            for entry in edits:
                text = _apply_claude_edit(text, _as_dict(entry))
        return text
    return None


def resulting_content(event: dict[str, object], harness: str, file: Path) -> str | None:
    """Reconstruct the post-edit file content from either harness's PreToolUse payload."""
    if harness == "antigravity":
        return _reconstruct_antigravity(event, file)
    return _reconstruct_claude(event, file)


def _check_managed_files(root: Path, relative: Path) -> tuple[str, str] | None:
    parts = [part.lower() for part in relative.parts]
    if (len(parts) == 1 and parts[0] in MANAGED_ROOT_FILES) or (
        parts and parts[0] in MANAGED_ROOT_DIRS
    ):
        key = parts[0]
        # Only block CHANGELOG.md when release-please actually owns versioning in this repo.
        if key == "changelog.md" and _release_please_paths(root)[0] is None:
            return None
        msg = (
            f"Blocked: {relative} is owned by {_MANAGED_OWNERS[key]}, not hand-edited. "
            "Update it through its owning tool instead."
        )
        return ("deny", msg)
    return None


def _release_please_paths(root: Path) -> tuple[Path | None, Path | None]:
    """Return ``(manifest_path, config_path)`` preferring repo root with ``.config/`` fallback."""
    for base in (root, root / ".config"):
        manifest = base / _MANIFEST_NAME
        if manifest.is_file():
            config = base / _CONFIG_NAME
            return manifest, config if config.is_file() else None
    return None, None


def _manifest_version(data: dict[str, object]) -> str | None:
    if "." in data and isinstance(data["."], str):
        return data["."]
    if len(data) == 1:
        sole = next(iter(data.values()))
        return sole if isinstance(sole, str) else None
    return None


def _extract_extra_paths(root: Path, pkg_root: Path, extras: object) -> set[Path]:
    found: set[Path] = set()
    if not isinstance(extras, list):
        return found
    for extra in extras:
        extra_path = _as_dict(extra).get("path") if isinstance(extra, dict) else extra
        if isinstance(extra_path, str) and extra_path:
            found.add((pkg_root / extra_path).resolve())
            found.add((root / extra_path).resolve())
    return found


def _version_carriers(root: Path, manifest: Path, config: Path | None) -> dict[Path, str | None]:
    """Map each version-carrying file to its owning package key (``None`` for the manifest)."""
    carriers: dict[Path, str | None] = {manifest.resolve(): None}
    if config is None:
        return carriers
    try:
        raw = json.loads(config.read_text(encoding="utf-8"))
    except OSError:
        return carriers
    except UnicodeDecodeError:
        return carriers
    except json.JSONDecodeError:
        return carriers
    cfg = _as_dict(raw)
    for path in _extract_extra_paths(root, root, cfg.get("extra-files")):
        carriers[path] = "."
    for pkg_key, pkg in _as_dict(cfg.get("packages")).items():
        pkg_root = root if pkg_key == "." else root / pkg_key
        for path in _extract_extra_paths(root, pkg_root, _as_dict(pkg).get("extra-files")):
            carriers[path] = pkg_key
    return carriers


def _versions_in(content: str, file: Path) -> list[str]:
    name = file.name.lower()
    if name == "pyproject.toml":
        try:
            data = tomllib.loads(content)
        except tomllib.TOMLDecodeError:
            return []
        version = _as_dict(data.get("project")).get("version")
        return [version] if isinstance(version, str) else []
    if name == "galaxy.yml":
        return [m.group(1) for m in _GALAXY_VERSION_RE.finditer(content)]
    return []


def _load_manifest(manifest: Path) -> tuple[dict[str, object] | None, str | None]:
    try:
        raw = json.loads(manifest.read_text(encoding="utf-8"))
    except OSError as exc:
        return None, f"guard_edits: couldn't read {manifest.name} ({exc}); failing open."
    except UnicodeDecodeError as exc:
        return None, f"guard_edits: non-UTF-8 {manifest.name} ({exc}); failing open."
    except json.JSONDecodeError as exc:
        return None, f"guard_edits: invalid JSON in {manifest.name} ({exc}); failing open."
    return (raw, None) if isinstance(raw, dict) else (None, None)


def _check_manifest_edit(manifest: Path, content: str) -> tuple[str, str]:
    current, err = _load_manifest(manifest)
    if err is not None:
        return ("warn_allow", err)
    try:
        updated = json.loads(content)
    except json.JSONDecodeError:
        msg = (
            f"Blocked: this edit would leave {manifest.name} with invalid JSON. "
            "Let release-please's Release PR own manifest updates."
        )
        return ("deny", msg)
    if current is None or not isinstance(updated, dict):
        msg = (
            f"Blocked: {manifest.name} must remain a JSON object mapping packages to versions. "
            "Let release-please's Release PR own manifest updates."
        )
        return ("deny", msg)
    changed = sorted(k for k in set(current) | set(updated) if current.get(k) != updated.get(k))
    if not changed:
        return ("allow", "")
    msg = (
        f"Blocked: this edit changes release-please version(s) for {', '.join(changed)} in "
        f"{manifest.name}. Let release-please's Release PR own version bumps."
    )
    return ("deny", msg)


def _resolve_canonical(current: dict[str, object] | None, pkg_key: str | None) -> str | None:
    if current is None:
        return None
    if pkg_key is not None and isinstance(current.get(pkg_key), str):
        return str(current[pkg_key])
    return _manifest_version(current)


def _check_carrier_version(
    manifest: Path,
    file: Path,
    content: str,
    pkg_key: str | None,
) -> tuple[str, str] | None:
    current, err = _load_manifest(manifest)
    if err is not None:
        return ("warn_allow", err)
    canonical = _resolve_canonical(current, pkg_key)
    if canonical is None:
        msg = (
            f"guard_edits: couldn't resolve canonical version for {pkg_key or '.'} from "
            f"{manifest.name}; failing open."
        )
        return ("warn_allow", msg)
    new_versions = _versions_in(content, file)
    old_versions = _versions_in(_read_existing(file), file)
    if old_versions and not new_versions:
        msg = (
            f"Blocked: this edit removes the release-please-managed version from {file.name} "
            f"(canonical version is {canonical})."
        )
        return ("deny", msg)
    drifted = [ver for ver in new_versions if ver != canonical]
    if not drifted:
        return None
    msg = (
        f"Blocked: this edit sets version in {file.name} to {drifted[0]}, but release-please's "
        f"canonical version is {canonical}. Let release-please's Release PR own version bumps."
    )
    return ("deny", msg)


def _check_release_please(root: Path, file: Path, content: str) -> tuple[str, str] | None:
    manifest, config = _release_please_paths(root)
    if manifest is None:
        return None
    carriers = _version_carriers(root, manifest, config)
    matched = next((pkg for path, pkg in carriers.items() if _same_path(file, path)), "NONE")
    if matched == "NONE":
        return None
    if _same_path(file, manifest.resolve()):
        return _check_manifest_edit(manifest, content)
    return _check_carrier_version(manifest, file, content, matched)


def _existing_tool_tables(file: Path) -> dict[str, object]:
    try:
        parsed = tomllib.loads(_read_existing(file))
    except tomllib.TOMLDecodeError:
        return {}
    return _as_dict(parsed.get("tool"))


def _standalone_config_for(root: Path, tool_name: str) -> str | None:
    for base_rel in (Path(), Path(".config")):
        for candidate in STANDALONE_TOOL_CONFIGS[tool_name]:
            rel = base_rel / candidate
            if (root / rel).is_file():
                return rel.as_posix()
    return None


def _check_duplicate_pyproject_config(
    root: Path,
    file: Path,
    relative: Path,
    content: str,
) -> tuple[str, str] | None:
    if relative.as_posix().lower() != "pyproject.toml":
        return None
    try:
        parsed = tomllib.loads(content)
    except tomllib.TOMLDecodeError:
        return None
    tools = _as_dict(parsed.get("tool"))
    before_tools = _existing_tool_tables(file)
    for tool_name in STANDALONE_TOOL_CONFIGS:
        if tool_name not in tools:
            continue
        # Only block when the edit introduces or modifies `[tool.<name>]` — never trap an
        # unrelated edit in an external repo that already carried both files.
        if tool_name in before_tools and before_tools[tool_name] == tools[tool_name]:
            continue
        standalone = _standalone_config_for(root, tool_name)
        if standalone is not None:
            msg = (
                f"Blocked: `[tool.{tool_name}]` in pyproject.toml duplicates standalone "
                f"config `{standalone}`. Edit `{standalone}` instead."
            )
            return ("deny", msg)
    return None


def _lexical_target(event: dict[str, object], raw_path: str) -> Path:
    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        cwd = event.get("cwd")
        base = Path(cwd).expanduser() if isinstance(cwd, str) and cwd else Path.cwd()
        candidate = base / candidate
    return Path(os.path.normpath(candidate))


def _check_managed_for_path(path: Path) -> tuple[str, str] | None:
    root = project_root(path.parent)
    if root is None:
        return None
    try:
        relative = path.relative_to(root)
    except ValueError:
        return None
    return _check_managed_files(root, relative)


def _repo_context(resolved: Path) -> tuple[Path, Path] | None:
    root = project_root(resolved.parent)
    if root is None:
        return None
    try:
        return (root, resolved.relative_to(root))
    except ValueError:
        return None


def decide(event: dict[str, object]) -> tuple[str, str]:
    """Evaluate all edit guards and return ``(action, message)``."""
    harness = detect_harness(event)
    raw_path = _edited_path(event, harness)
    if not raw_path:
        return ("allow", "")

    lexical = _lexical_target(event, raw_path)
    resolved = lexical.resolve()
    # Check managed root files against BOTH the lexical path (catches symlinks inside a repo
    # pointing outside) and the resolved path (catches symlinks pointing into a repo).
    for candidate in (lexical, resolved):
        if (managed := _check_managed_for_path(candidate)) is not None:
            return managed

    repo_ctx = _repo_context(resolved)
    content = resulting_content(event, harness, resolved) if repo_ctx is not None else None
    if repo_ctx is None or content is None:
        return ("allow", "")
    root, relative = repo_ctx

    rp_result = _check_release_please(root, resolved, content)
    if rp_result is not None and rp_result[0] == "deny":
        return rp_result
    if (dup := _check_duplicate_pyproject_config(root, resolved, relative, content)) is not None:
        return dup
    return rp_result if rp_result is not None else ("allow", "")


def emit(harness: str, action: str, message: str) -> None:
    """Write the harness-appropriate PreToolUse JSON response to stdout."""
    if harness == "antigravity":
        if action == "deny":
            payload: dict[str, object] = {"decision": "deny", "reason": message}
        elif action == "warn_allow":
            sys.stderr.write(f"{message}\n")
            payload = {"decision": "allow", "reason": message}
        else:
            payload = {"decision": "allow"}
        sys.stdout.write(json.dumps(payload) + "\n")
        return

    if action == "deny":
        claude_payload = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": message,
            }
        }
        sys.stdout.write(json.dumps(claude_payload) + "\n")
    elif action == "warn_allow":
        sys.stderr.write(f"{message}\n")
        sys.stdout.write(json.dumps({"systemMessage": message}) + "\n")


def main() -> None:
    """Read a PreToolUse JSON event from stdin and emit the guard decision."""
    raw = sys.stdin.read().strip()
    if not raw:
        return
    try:
        event = json.loads(raw)
    except json.JSONDecodeError:
        return
    if not isinstance(event, dict):
        return
    harness = detect_harness(event)
    action, message = decide(event)
    emit(harness, action, message)


if __name__ == "__main__":
    main()
