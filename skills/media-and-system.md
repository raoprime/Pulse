---
name: media-and-system
triggers: volume, sound, mute, unmute, play, pause, next, previous, song, music, spotify, brightness, awaaz
apps: spotify, vlc, wmplayer
description: Instant media playback and system volume control
---
- For volume & media, use `system_control` in 1 step instead of opening Settings:
  - `system_control("volume_up")`, `system_control("volume_down")`, `system_control("volume_mute")`
  - `system_control("media_play_pause")`, `system_control("media_next")`, `system_control("media_prev")`
- For screen brightness, open Quick Settings with `hotkey(["win", "a"])` or `open_app("ms-settings:display")`.
