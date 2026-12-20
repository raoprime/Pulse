# Working on Pulse

Follow the [setup guide](README.md#quick-start). Use Windows for native rendering and desktop integration. Install Node.js for JavaScript syntax checks.

## Source map

| Area | Files |
| --- | --- |
| Launch, API and UI | `run.py`, `pulse/server.py`, `static/` |
| Planning and approval | `pulse/agent.py`, `pulse/safety.py`, `pulse/providers.py` |
| Desktop interaction | `pulse/desktop.py`, `pulse/vision_ui.py`, `pulse/win_tools.py` |
| Voice and video | `pulse/live.py`, `pulse/audio_io.py`, `pulse/capture_stream.py` |
| Native display | `pulse/floating.py`, `pulse/win_text.py`, `pulse/win_layered.py` |

## Local checks

From the repository root with the virtual environment active, run

```powershell
python -m compileall -q pulse
python -m unittest -v test_pulse test_updates
node --check static/app.js
node --check static/fluid.js
```

Use fake contacts and mocked input for messaging tests. The optional `python test_audio_debug.py` command opens the microphone for five seconds. Run it only when you intend to test a real device.

Preserve the fixed 548 × 128 overlay canvas, DIB caching and isolated WinDLL handles in the text renderer. Keep floating startup opt-in. Include a regression test and describe any real-device testing in your pull request.
