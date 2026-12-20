# SPDX-FileCopyrightText: © 2026 Tyler Nivin
# SPDX-License-Identifier: MIT

# Activate mise before aliases.zsh and zz-atuin.zsh so mise-managed tools are on
# PATH when later conf.d snippets probe for them. Non-interactive/login shells get
# ~/.local/share/mise/shims from ~/.zshenv.
if [[ -o interactive ]] && command -v mise >/dev/null 2>&1; then
    eval "$(mise activate zsh)"
fi
