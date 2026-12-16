ABOGEN EPUB 3 FOR WINDOWS   |   PORT 8808   |   OPUS DEFAULT

Keep this package for a fresh installation. Your working installation
needs no action. Setup refuses to overwrite an existing installation.

Based on jpotelle/abogen commit c1e7c92b with the local chapter heading,
quiet FFmpeg, Edit and Run as New Job and per-job audio format changes.
The main recording starts in Opus. A saved choice in Settings takes
precedence. A job can override it without changing the saved choice.
A copy starts with the completed job's format. Separate chapter files
retain their independent setting. EPUB 3 remains an optional output.
Opus uses a 16 kbps variable bitrate target for the main narration
and any separate chapters saved as Opus.
New EPUBs store the recording without ZIP compression so readers can
seek directly. Text and synchronization files remain compressed.

INSTALL
Extract this outer ZIP to a local folder. Leave setup\source.zip intact.
Double-click Install.cmd as your normal Windows user. The installer checks
the bundled source against its SHA-256 digest and uses uv and PowerShell 7
to install a private Python 3.12 environment for your NVIDIA desktop.
Internet access and several GB of space are needed for dependencies and
voice models. The application files and MIT license are bundled.

The setup checks PyTorch 2.11.0+cu128, NVIDIA GPU availability, a brief
Kokoro Heart synthesis, FFmpeg, FFprobe and the Web UI. The speech check
runs locally in memory. No book or sample from your collection is needed.
If setup fails, copy the last error from the window or consult install.log.
After resolving the problem, you can rerun Install.cmd for this build.

START AND STOP
Double-click Start Abogen EPUB 3 on the desktop. Allow time for startup.
Open http://127.0.0.1:8808/ manually. Startup opens no browser or terminal.
Only this computer can connect to that address. Closing your browser tab
leaves the server running. Start and Stop are silent on normal operation.
If the dashboard is unavailable, check server.log in the folder below.

Save any edits first. Double-click Stop Abogen EPUB 3 to shut down.
The shortcut will leave the server running if a job is active, waiting or
paused. Finish or cancel those jobs before trying again.

LOCATION
Paste %LOCALAPPDATA%\Abogen-EPUB3 into File Explorer.
  app          Verified source, plugins and license
  venv         Dedicated Python and installed packages
  data         Settings, uploaded files and queue
  cache        Local application and model cache
  output       Default output location
  install.log  Setup details
  server.log   Server and conversion diagnostics
Logs can include text from a book. Review before sharing.

No personal settings, books, job history or logs are bundled.
The application still reports version 1.3.1. Its base source is at
https://github.com/jpotelle/abogen/commit/c1e7c92b58ee715d8974663797337377742353d8
