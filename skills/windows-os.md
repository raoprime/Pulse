---
name: windows-os
triggers: windows, window, desktop, minimize, maximize, snap, switch, settings, wifi, bluetooth, screenshot, lock, taskbar, start
apps: explorer, shellexperiencehost, systemsettings
description: Fast 1-step Windows 11/10 OS navigation, window management, and Settings URIs
---
- Prefer `open_app` over clicking Start Menu or Desktop icons! Examples:
  - `open_app("notepad")`, `open_app("calc")`, `open_app("explorer")`, `open_app("wt")` (Terminal), `open_app("ms-settings:network-wifi")`, `open_app("ms-settings:bluetooth")`, `open_app("ms-settings:display")`, `open_app("ms-settings:sound")`.
- Prefer `focus_window("title")` to switch to an already-open app instead of Alt+Tab guessing.
- Window snapping & desktop shortcuts:
  - Minimize all / show desktop: `hotkey(["win", "d"])`
  - Snap window left/right/maximize: `hotkey(["win", "left"])`, `hotkey(["win", "right"])`, `hotkey(["win", "up"])`
  - Task Manager: `hotkey(["ctrl", "shift", "esc"])`
  - Quick Settings (Wi-Fi, Bluetooth, Brightness): `hotkey(["win", "a"])`
  - Clipboard history: `hotkey(["win", "v"])`
  - Close active window: `hotkey(["alt", "f4"])`
