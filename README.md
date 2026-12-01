# ChatGPT Desktop Outline

A floating Windows pane for navigating ChatGPT Desktop conversations. Each question opens a block containing the section headings from its answer.

## Run the portable Windows package

Extract the complete Windows x64 ZIP and open **ChatGPT Desktop Outline.exe**. Keep the `_internal` folder with the EXE. The packaged app opens the outline and queue together.

## Run from source on Windows

1. Extract all files into one folder. Use Windows Python 3.10 or later with Tcl/Tk.
2. If `comtypes` is missing, install it once from PowerShell with `py -m pip install comtypes`.
3. Double-click **Launch Outline.cmd** in File Explorer. The launcher uses Windows Python’s `pyw.exe`, so the outline runs without keeping a console open. You can also create a desktop shortcut to the launcher.
4. Open a conversation in ChatGPT Desktop. Click **Attach to window**, then click ChatGPT within three seconds. Move the pane beside it.
5. Double-click a question or heading, or select it and press Enter, to place it near the top of the conversation. Click a dimmed question once to return to its saved position and reopen the answer's outline when it loads.

## Question Queue preview

Double-click **Launch Queue Preview.cmd** to open the outline and Question Queue side by side. Attach the outline to ChatGPT Desktop as usual. The queue also works before attaching.

Use **Hide queue** to fold away the entire queue pane. **Show queue** restores it with the current chapter, selection, and draft. **Alt+Shift+Q** brings the preview forward, reopens the queue, and focuses the question field. If another app already registered the shortcut, click the preview window first.

1. Select a **Chapter** or click **New**. Add a question and any optional **Reading context**, such as an excerpt, URL, page number, or attempted explanation. Click **Add question** or press **Ctrl+Enter** in the form.
2. The list shows open questions in order. Select a question to edit, reorder, or resolve it. **Show resolved** displays saved resolved questions in gray with a strikethrough. Select **Reopen** to move one back to the open list. **Delete** is available for open questions. Question IDs stay stable within each chapter.
3. Click **Preview prompt** to review the generated text. **Copy study prompt** or **Ctrl+Shift+Enter** copies the prompt for the current chapter. Open questions get answers and a coverage map. Resolved questions appear separately as background for connections that help explain the open questions.

The preview saves its own queue under `%LOCALAPPDATA%\ChatGPT Desktop Outline\question-queue-preview.json`. Browser extension data stays in the browser. The preview sends no prompts automatically.

## Check the Q&A outline

- Scroll through two answers that have similarly named headings. Each answer's headings should stay under its own question, and the block in view should expand.
- Scroll far enough away for ChatGPT to unload both a question and its answer. The block should dim and fold. If the question is still available, its row stays legible while unloaded headings dim. Click a dimmed question to return to its saved position.
- Blocks are numbered in the order of the questions found so far. Finding earlier questions can change the displayed numbers. An answer whose question has not been identified stays out of the outline until it can be matched.
- Every question can expand. If the pane has found no headings, the expanded row explains what has been detected.
- A blue marker and **Generating…** identify the latest question while ChatGPT exposes its Stop control. Partial headings appear as they’re detected. The outline waits about 650 ms between idle scans and 200 ms during generation, plus the time Windows takes to read the conversation.
- **Stopped** appears on the question when the pane sees the reply's stop notice or detects the Stop button being pressed while attached to that conversation. To check a quick interruption, send a question and press Stop before the next outline refresh. The question should show **Stopped** even if no headings appeared. Partial headings stay under the question. A red × and **No answer seen** mark questions for which the pane has yet to detect a reply. An amber square marks **Stopped**. Older interruptions require a stop notice from the app.
- Jumping depends on the scroll actions and positions ChatGPT exposes to Windows. If the saved position has shifted or is unavailable, scroll nearby or use **Ctrl+F**.
- The cache clears on reattach or when the app reports a different conversation identity. Use **Clear outline** after editing or regenerating a reply if you want to rescan from scratch.

The pane makes no network calls. The outline keeps its chat cache in memory. The Q&A cache and navigation were checked with simulated accessibility data. Live verification in ChatGPT Desktop on Windows is pending.

## Build the portable Windows package

Use 64-bit Windows Python 3.14 with Tcl/Tk. From the source folder, run:

```powershell
py -3.14 -m venv .release-build\venv
.\.release-build\venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.release-build\venv\Scripts\python.exe .\packaging\build_windows.py
```

The ZIP and its SHA-256 checksum are written to `dist`. The package includes a quick-start guide and third-party license notices.

## Apply the change to an existing Git checkout

Extract `qa-outline.patch` to a separate folder. From a clean checkout with the previous stopped-reply update applied, run `git am --3way /path/to/qa-outline.patch`. The patch contains the standalone outline version.
