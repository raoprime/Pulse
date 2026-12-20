<div align="center">

<img src="docs/pulse.svg" width="100%" alt="Pulse — Voice control for Windows 11" />

# Pulse

**Ask questions, follow on-screen guidance and control Windows in English, Hindi or Hinglish.**

[![Windows checks](https://github.com/raoprime/Pulse/actions/workflows/windows.yml/badge.svg)](https://github.com/raoprime/Pulse/actions/workflows/windows.yml)
[![Release](https://img.shields.io/github/v/release/raoprime/Pulse?color=0891b2)](https://github.com/raoprime/Pulse/releases/latest)
![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white)

![Status](https://img.shields.io/badge/status-experimental-d97706?style=flat-square)

**[Download for Windows · Python required](https://github.com/raoprime/Pulse/releases/latest)** · [Quick start](#quick-start) · [हिन्दी गाइड](docs/HINDI.md) · [How it works](#how-it-works) · [Updates](UPDATES.md) · [Contributing](CONTRIBUTING.md)

</div>

<p align="center"><img src="docs/live.png" width="500" alt="Pulse floating voice bar with cyan audio waves" /></p>

## Three ways to use Pulse

| Mode | Try saying or typing | What to expect |
| --- | --- | --- |
| **Ask** | “What is 17 + 25?” | An answer without desktop input. |
| **Guide** | “Show me where to change the font.” | On-screen pointers and annotations. You handle the controls. |
| **Act** | “Open Notepad.” | Pulse can use Windows tools, clicks and keyboard input. |

Pulse understands a range of English, Hindi and Hinglish commands. The floating voice bar stays hidden on normal startup. Press **Alt + Shift + Space** to toggle it.

> [!IMPORTANT]
> **Messages stay in draft mode.** Pulse is designed to stop after typing. Review the recipient and text yourself, then send manually. Keep the desktop in view. Speech recognition, focus detection and model decisions can be wrong.

## Quick start

Download **Pulse-Windows-0.3.0.zip** from [Releases](https://github.com/raoprime/Pulse/releases/tag/v0.3.0) and extract it. Use Windows 11 with Python 3.12 or newer, Tcl/Tk and the Microsoft Edge WebView2 runtime. Open PowerShell in the folder containing `run.py`.

Already using Pulse? See [update instructions](UPDATES.md) for the smaller update package.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

1. In **Settings**, choose a provider and model. Enter your own API key if the provider requires one. Provider usage may cost money.
2. Try **Ask** first. For visual tasks, select a vision-capable model and grant screen access when prompted.
3. Test **Act** in an empty Notepad window using sample text. Use **Stop** to cancel. Press **Esc twice** for the agent’s emergency stop.
4. For Live Voice, configure a compatible Gemini Live model and allow microphone access in Windows. Start the floating interface directly with `python run.py --floating` using the virtual environment.

## How it works

```mermaid
flowchart LR
    A[Voice or text] --> B{Task}
    B --> C[Local command]
    B --> D[Vision planner]
    E[Screen and Windows controls] --> D
    C --> F[Safety checks]
    D --> F
    F --> G[Desktop action]
    G --> H[Check result]
    H -->|Next step| D
    H --> I[Finish or pause]
```

- **Screen awareness** uses Windows UI Automation, visual targets and a rolling screen buffer. Continuous capture is configured for 1 FPS. Verification may request extra screenshots.
- **Native overlay** renders a floating Windows voice bar with Hindi and English captions.
- **Skills** are editable [Markdown playbooks](skills/) for WhatsApp, Chrome, File Explorer, VS Code and Windows controls.
- **Model routing** supports multiple providers and compatible endpoints. Availability depends on the selected model and credentials.

## Privacy and control

Pulse stores configuration, credentials and task history under `%APPDATA%\Pulse`. Treat this folder as private. Remote models can receive screen images, audio, prompts and task context. Close sensitive windows before granting access. Keep the local control server on loopback and review update sources before installing.

See [security guidance](SECURITY.md), [development and tests](CONTRIBUTING.md) and [update packaging](UPDATES.md).

Pulse is an independent experimental project. It is not affiliated with OpenAI, Google or Microsoft.

## Help improve Pulse

If Pulse saved you a few clicks, a GitHub star helps others discover it. [Report a bug](https://github.com/raoprime/Pulse/issues/new/choose) with a sample command, Windows version and expected result. Replace private details with examples.

Next areas for testing include noisy microphones, similar contact names and focus changes while typing. [See the release history](CHANGELOG.md).
