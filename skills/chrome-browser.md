---
name: chrome-browser
triggers: chrome, browser, edge, brave, website, url, google, youtube, search, tab, incognito, download, bookmark, scroll
apps: chrome, msedge, brave, firefox
description: Keyboard-first web browsing, search, and tab control
---
- To open a website or Google search immediately, use `open_url("https://...")` or `web_search("query")` in 1 step!
- Inside an already-open browser:
  - Focus address bar: `hotkey(["ctrl", "l"])` -> `type_text("url or search")` -> `key("enter")`
  - New tab: `hotkey(["ctrl", "t"])` | Close tab: `hotkey(["ctrl", "w"])` | Reopen closed tab: `hotkey(["ctrl", "shift", "t"])`
  - Switch tabs: `hotkey(["ctrl", "tab"])` or `hotkey(["ctrl", "1"])`..`["ctrl", "8"]`
  - Find on page: `hotkey(["ctrl", "f"])` -> `type_text("keyword")` -> `key("enter")`
  - Reload: `hotkey(["ctrl", "r"])` | Downloads: `hotkey(["ctrl", "j"])` | Incognito: `hotkey(["ctrl", "shift", "n"])`
- On YouTube: `k` or `space` pauses/plays, `f` fullscreen, `m` mute, `/` focuses search bar.
