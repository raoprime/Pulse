---
name: file-explorer
triggers: folder, file, explorer, downloads, documents, desktop, rename, delete, copy, paste, zip, path, dhund, find
apps: explorer
description: Fast 1-step folder jump, file search, and File Explorer navigation
---
- To jump straight to a folder or file in 1 step, use `open_path`:
  - `open_path("downloads")`, `open_path("desktop")`, `open_path("documents")`, or a full path `open_path("C:\\path\\to\\file")`.
- To locate a file by name WITHOUT opening Explorer, use `find_files("keyword")` first, then `open_path` on the exact result!
- Open Explorer directly if needed: `open_app("explorer")` or `hotkey(["win", "e"])`.
- Jump to a path inside open Explorer: `hotkey(["alt", "d"])` -> `type_text("path")` -> `key("enter")`.
- Common Explorer shortcuts:
  - New folder: `hotkey(["ctrl", "shift", "n"])`
  - Rename selected item: `key("f2")`
  - Search current folder: `hotkey(["ctrl", "f"])`
  - Properties: `hotkey(["alt", "enter"])`
  - Up one folder: `hotkey(["alt", "up"])`
