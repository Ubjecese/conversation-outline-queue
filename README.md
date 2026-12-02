# ChatGPT Desktop Outline & Question Queue Sidebar

> This project is mostly AI-generated.

A floating Windows pane for navigating ChatGPT Desktop conversations by question and answer section headings, paired with a Question Queue preview.

## Quick Start

### Portable Windows Package
1. Extract the complete Windows x64 ZIP and keep `_internal` alongside **ChatGPT Desktop Outline.exe**.
2. Run **ChatGPT Desktop Outline.exe** to open the outline and queue together.

### Run from Source (Windows)
1. Extract all files into one folder (requires Windows Python 3.10+ with Tcl/Tk).
2. Install `comtypes` if needed:
   ```powershell
   py -m pip install comtypes
Double-click Launch Outline.cmd (uses pyw.exe without keeping a console window open).

## Usage

### Outline Navigation

* Click **Attach to window**, then click ChatGPT Desktop within 3 seconds and place the pane beside it.

* Double-click a question or heading (or select it and press `Enter`) to jump near that spot in the conversation.

* Click a dimmed question to return to its saved position; use **Clear outline** after editing or regenerating replies to rescan.

### Question Queue Preview

* Run `Launch Queue Preview.cmd` to open the outline and queue side by side (works before or after attaching).

* Toggle the pane with **Hide queue / Show queue**, or press `Alt+Shift+Q` to focus the question field.

* Manage questions by chapter: add with Add question(`Ctrl+Enter`), edit/reorder/resolve in the list, toggle Show resolved, and copy study prompts with **Preview prompt** or **Copy study prompt** (`Ctrl+Shift+Enter`).

## Notes & Limitations

* **Local & offline**: Makes no network calls, keeps chat outline cache in memory, and stores queue data locally at `%LOCALAPPDATA%\ChatGPT Desktop Outline\question-queue-preview.json` (does not send prompts automatically).

* **Navigation & status**: Jumping relies on accessibility positions exposed by ChatGPT; use nearby scrolling or `Ctrl+F` if a position shifts. Replies show **Generating…**, **Stopped**, or **No answer seen based on detected UI state**.

## Building & Contributing
* **Build Windows package**: See `packaging/build_windows.py` (uses 64-bit Windows Python 3.14 with Tcl/Tk and outputs to dist).

* **Git patch**: Apply `qa-outline.patch` onto a clean checkout with `git am --3way /path/to/qa-outline.patch`.