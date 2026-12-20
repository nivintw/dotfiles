# SPDX-FileCopyrightText: © 2026 Tyler Nivin
# SPDX-License-Identifier: MIT

# zsh always reads ~/.zshenv (before it even knows ZDOTDIR exists), so this is the one
# file that must live at the real $HOME rather than under the XDG-style tree below.
# Setting ZDOTDIR here redirects every other zsh startup file (.zshrc, .zprofile, …) to
# home/.config/zsh/, mirroring fish's ~/.config/fish/ layout.
export ZDOTDIR="$HOME/.config/zsh"

# Expose ~/.local/bin (uv, claude CLI) and mise shims to non-interactive zsh sessions
# (GUI apps, IDE linters, and AI hook subprocesses). Login shells re-prepend both in
# $ZDOTDIR/.zprofile after macOS /etc/zprofile's path_helper, and interactive shells
# layer live `mise activate zsh` on top via conf.d/03_mise.zsh.
for _p in "$HOME/.local/bin" "${XDG_DATA_HOME:-$HOME/.local/share}/mise/shims"; do
    if [[ -d "$_p" && ":$PATH:" != *":$_p:"* ]]; then
        export PATH="$_p:$PATH"
    fi
done
unset _p
