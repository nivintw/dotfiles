# SPDX-FileCopyrightText: © 2026 Tyler Nivin
# SPDX-License-Identifier: MIT

# On macOS, /etc/zprofile runs /usr/libexec/path_helper AFTER ~/.zshenv, which pushes
# /usr/bin ahead of user paths in non-interactive login shells (`zsh -lc ...`). Re-prepend
# ~/.local/bin and mise shims here so login shells resolve uv and mise tools before system
# binaries (e.g. Apple's /usr/bin/jq).
typeset -U path
for _p in "$HOME/.local/bin" "${XDG_DATA_HOME:-$HOME/.local/share}/mise/shims"; do
    [[ -d "$_p" ]] && path=("$_p" $path)
done
unset _p
