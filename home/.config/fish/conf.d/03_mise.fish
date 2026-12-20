# SPDX-FileCopyrightText: © 2026 Tyler Nivin
# SPDX-License-Identifier: MIT

# Activate mise before aliases.fish and zz-atuin.fish so mise-managed tools (atuin,
# zoxide, starship, …) are on PATH when later conf.d snippets probe for them.
# Interactive shells use live hooks (`mise activate fish`); non-interactive shells
# use shims (`mise activate fish --shims`) so scripts, hooks, and IDE subprocesses
# resolve mise-managed binaries cleanly.
if command -q mise
    if status is-interactive
        mise activate fish | source
    else
        mise activate fish --shims | source
    end
end
