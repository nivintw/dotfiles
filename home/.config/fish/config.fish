# SPDX-FileCopyrightText: © 2026 Tyler Nivin
# SPDX-License-Identifier: MIT

# In VS Code, override Tide with a plain prompt — the Tide prompt breaks AI
# terminal tool output parsing. Tide is the default everywhere else (via Fisher).
if test "$TERM_PROGRAM" = vscode
    function fish_prompt
        echo (prompt_pwd)' $ '
    end
end

# Guard each init on its tool being present so a machine without zoxide
# (e.g. a fresh clone, mid-bootstrap) doesn't spew "command not found" per shell.
command -q zoxide; and zoxide init fish | source

# Ensure op (1Password CLI) biometric unlock works in iTerm2.
set -gx OP_BIOMETRIC_UNLOCK_ENABLED true
