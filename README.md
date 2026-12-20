<div align="center">

<img src="docs/live.png" width="500" alt="Pulse live voice overlay with cyan audio waves" />

# Pulse

**A voice and keyboard assistant for Windows 11**

Ask a question, get on-screen guidance, or let Pulse carry out a desktop task.

![Windows 11](https://img.shields.io/badge/Windows_11-0078D4?style=flat-square&logo=windows&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Version](https://img.shields.io/badge/version-0.3.0-0891b2?style=flat-square)
![Status](https://img.shields.io/badge/status-experimental-d97706?style=flat-square)

[Quick start](#quick-start) · [हिन्दी गाइड](docs/HINDI.md) · [How it works](#how-it-works) · [Updates](UPDATES.md) · [Contributing](CONTRIBUTING.md)

</div>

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

Use Windows 11 with Python 3.12 or newer, Tcl/Tk, Git and the Microsoft Edge WebView2 runtime. Run these commands in PowerShell from the downloaded repository folder.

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
