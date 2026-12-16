<p align="center">
  <img src="zyros/hud/zyros-logo.svg" width="220" alt="Zyros">
</p>

<h1 align="center">A voice assistant for Windows that can work with your files</h1>

<p align="center">
  Run a local model, review actions before they happen, and turn repeated tasks into workflows.
</p>

<p align="center">
  <a href="https://github.com/erpovy/zyros/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/erpovy/zyros?color=edbd64&label=Windows%20x64"></a>
  <a href="https://github.com/erpovy/zyros/actions/workflows/windows-release.yml"><img alt="Windows build" src="https://github.com/erpovy/zyros/actions/workflows/windows-release.yml/badge.svg"></a>
  <a href="https://github.com/erpovy/zyros/releases"><img alt="Release downloads" src="https://img.shields.io/github/downloads/erpovy/zyros/total?color=438579"></a>
  <a href="LICENSE"><img alt="License MIT" src="https://img.shields.io/badge/license-MIT-438579"></a>
</p>

<p align="center">
  <b><a href="https://github.com/erpovy/zyros/releases/latest">Download for Windows</a></b> ·
  <a href="#first-run">First run</a> ·
  <a href="README.tr.md">Türkçe</a> ·
  <a href="CONTRIBUTING.md">Contribute</a>
</p>

![Illustrated workflow showing two spreadsheet reviews and a Word report](workspace.svg)

## Try a real task

Suppose a supplier sends you two Excel catalogs. Before combining them, you want to catch duplicate headings and broken references.

1. Open **Workspace** with **Ctrl+Shift+J** and select **Files**.
2. Choose the spreadsheets, review the planned checks and start the background review. Zyros can inspect two files at once, with up to six selected per batch.
3. Expand each result, then choose **Word report** to save the findings. Your original spreadsheets stay untouched.

## Spotify desktop control (source build)

Sign in to Spotify for Windows and keep its window visible so Zyros can find a matching play button. Try “Play Numb by Linkin Park on Spotify”, “Pause Spotify”, “Resume Spotify”, or “Now playing on Spotify”.

If the Windows media service is unavailable, Zyros can still press a matching play button but cannot confirm playback. Check Spotify before repeating the command. Direct Spotify links only open the linked page.

## First run

Download the **Setup EXE** for an installed copy or extract the **win-x64 ZIP** for a portable copy. Compare the file hash with `SHA256SUMS.txt` on the same release page. The Windows binaries are currently unsigned.

**Language availability** · English support starts with version 3.2. The 3.0 packages have a Turkish interface. In 3.2, open **Settings → Language / Dil**, choose English or Türkçe and restart. Windows language detection is the default. Some advanced panels, skills and status messages remain in Turkish.

| You want to… | Set up |
| --- | --- |
| Work offline | Install llama-server and choose a compatible GGUF model. Add its matching vision projector for image understanding. |
| Start without a local model | Choose Gemini in Settings and provide your own API key. Prompts go to the provider. |
| Use English voice controls | Install multilingual Whisper and Piper Lessac (EN). Choose Piper as the voice engine. |
| Type without a microphone | Run with `--no-voice`. |

Try **“Zyros, open tasks”** or **“Zyros, open the workspace.”** Use **Ctrl+Alt+Z** to interrupt. Type `/workspace`, `/tasks` or `/workflows` for shortcuts.

## What can it do?

| Feature | How it works |
| --- | --- |
| Project memory | Keep notes per chat. Notes become part of that chat’s model context. |
| Document review | Search PDF pages, inspect spreadsheets, preview documents and export findings. |
| Desktop automation | Build reusable workflows, review task history and undo supported file operations. |
| Screen context | Use Windows OCR or a vision model. Continuous screen assistance is opt-in. |
| Mail and calendar | Open drafts in Gmail, Google Calendar or Outlook. You review and send or save. |
| Model routing | Choose a model, configure routing and track monthly cloud usage. An in-flight request can exceed a limit. |

### What leaves your PC?

Local inference can run without an API key after setup. Cloud models, web searches, connected tools and model downloads use the network. Mail and calendar drafts put form fields in URLs that can remain in browser history. Avoid sensitive data in drafts and notes. Review permissions before enabling third-party tools. Read the [security guide](SECURITY.md).

## Run from source

On Windows x64 with Python 3.11, open PowerShell in the repository root.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe -m zyros --no-voice
```

Remove `--no-voice` when you are ready to configure speech. The [contributor guide](CONTRIBUTING.md) covers tests and packaging.

### Architecture

```mermaid
flowchart LR
  A[Voice or keyboard] --> B[Desktop workspace]
  B --> C[Task queue]
  C --> D[Model router]
  D --> E[Local GGUF]
  D --> F[Cloud provider]
  C --> G[Permission checks]
  G --> H[Tools and workflows]
```

## Roadmap

- Finish translating advanced tools, errors and mobile controls.
- Add recorded walkthroughs and a gallery of reusable workflows.
- Measure startup time and memory use across Windows hardware.

Found a bug? [Open an issue](https://github.com/erpovy/zyros/issues/new/choose) with a reproducible example. Translation fixes and small workflows are welcome.

## License

Zyros code is available under the [MIT License](LICENSE). Third-party software, models and voices have their own licenses.
