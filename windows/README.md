# Windows 11 installer for kt-dev

Run **Abogen-Setup.exe** as your Windows user. Stop any servers using ports 8808 and 8810 first. Close both apps before repair or uninstall. This build targets x64 Windows 11. Setup checks for an NVIDIA device, prefers CUDA 12.8 and supports CPU narration. It records the verified device in installation.json. It never changes graphics drivers. After adding an NVIDIA GPU or driver, rerun Setup to provision CUDA support.

Setup needs an internet connection. It includes verified x64 copies of Python 3.12 and uv. It starts its own Python directly and creates the virtual environment locally. It downloads project dependencies and models during setup. It downloads the Microsoft Visual C++ x64 runtime if needed, which can prompt for administrator credentials. No preinstalled Python, uv, Git, PowerShell or CUDA Toolkit is required to run Setup. Allow room for several GB of downloads and a second copy of the environment during repair.

| Location | Purpose |
| --- | --- |
| `%LOCALAPPDATA%\Programs\Abogen` | Program, virtual environment, private tools and installation.json |
| `%LOCALAPPDATA%\Abogen` | Settings, uploads, queue, logs, cache and output |
| `%LOCALAPPDATA%\ChapterReview` | Browser preference and saved reviews |
| `HKCU\Software\Abogen` | Program path, manifest path and Git revision |

The wizard allows separate program, cache and output locations. Setup does not search for or copy old sessions. Files already in the selected data locations remain available. Reopen an unchanged book with the same TXT paragraph mode to use its saved review.

## Shortcuts

The desktop and the Abogen Start menu folder each contain four shortcuts. All run through pythonw without a console. Start Abogen opens the default browser on [port 8808](http://127.0.0.1:8808/). Start ChapterReview opens [port 8810](http://127.0.0.1:8810/) with a remembered browser choice when Firefox or Chrome is available. Starting an already running app reopens its page. The apps share an environment and can run independently.

Stop Abogen and Stop ChapterReview each request an orderly shutdown. Check for unsaved edits when a review is open. Force stop is limited to the selected server and its worker processes. It can interrupt a conversion. Closing the browser does not stop either server.

Abogen checks the system PATH for a working FFmpeg and ffprobe pair with Opus, MP3, AAC and FLAC support. Setup obtains a private fallback when necessary. No system PATH edits are made. Rerun Setup if system FFmpeg is removed. Check the selected pair in `%LOCALAPPDATA%\Abogen\logs\abogen.log`.

## Repair and uninstall

Run Setup again in the registered location to rebuild the application and environment. Setup backs up the managed program files while it verifies their replacements. See `%LOCALAPPDATA%\Abogen\logs\setup.log` for dependency installation details. Startup logs are in the same directory.

Windows Installed apps removes the program, environment, registration and shortcuts. Settings, shared reviews and private caches each have a separate removal prompt, defaulting to keep. Finished audiobooks, uploads and queue history are retained. Keep personal files outside the managed app, tools and venv folders.

## Build from the fork

On the build PC use Git, PowerShell 7, Windows tar.exe and Inno Setup 7. The build downloads pinned Python and uv archives and verifies both SHA-256 hashes before packaging. From a clean checkout of kt-dev run `pwsh.exe -NoProfile -File .\windows\build.ps1`. Supply `-Compiler` with the full ISCC.exe path for a custom compiler installation. The script packages the committed application, plugins, ChapterReview and launchers and produces `dist\Abogen-Setup.exe`. The installer verifies the source archive against the build checksum. Builds are unsigned.

The older windows/epub3 snapshot builder is not used for this distribution.

## Setup diagnostics

The first line of a setup failure identifies the failed step. The log at `%LOCALAPPDATA%\Abogen\logs\setup.log` includes the build revision, subprocess output and any Python traceback. Copy it before retrying if you want to preserve the error.

| Code | Operation |
| --- | --- |
| S01–S04 | Log creation and Microsoft Visual C++ runtime |
| S05–S08 | Unpacking Python, uv and the application, then launching Python |
| P01–P05 | Python version, archive integrity, setup arguments, directory and disk checks |
| P06 / P07 | Abogen port 8808 / ChapterReview port 8810 |
| P08–P13 | uv verification, file replacement and Python environment creation |
| P14 / P15 | Package installation / dependency checks |
| P16 / P17 | Installation metadata / starting the application checks |
| V01–V08 | Imports, device, FFmpeg, spaCy, review server, Kokoro, voice and web interface |

For example, `P14-DNS` means a host name could not be resolved while installing dependencies. `P14-TLS` identifies a certificate error at the same step. An exit code without a specific cause preserves the last diagnostic line.
