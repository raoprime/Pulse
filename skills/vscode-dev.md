---
name: vscode-dev
triggers: vscode, code, editor, terminal, git, python, file, save, run, debug
apps: code
description: VS Code keyboard shortcuts for files, commands, and terminal
---
- Open or focus VS Code: `open_app("code")` or `focus_window("Visual Studio Code")`.
- Essential shortcuts (much faster than menu clicking):
  - Quick Open file: `hotkey(["ctrl", "p"])` -> `type_text("filename")` -> `key("enter")`
  - Command Palette: `hotkey(["ctrl", "shift", "p"])`
  - Toggle integrated terminal: `hotkey(["ctrl", "grave"])`
  - Save file: `hotkey(["ctrl", "s"])`
  - Find in file: `hotkey(["ctrl", "f"])` | Find across project: `hotkey(["ctrl", "shift", "f"])`
