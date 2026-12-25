# Windows 11 installer for kt-dev

Run **Abogen-Setup.exe** and approve the Windows elevation prompt. Installation, repair and removal require administrator privileges. Abogen and ChapterReview run as the signed-in user. Close both apps before updating, repairing or uninstalling. This build targets x64 Windows 11. Setup checks for an NVIDIA device, prefers CUDA 12.8 and supports CPU narration. It records the verified device in installation.json. It never changes graphics drivers. After adding an NVIDIA GPU or driver, rerun Setup to provision CUDA support.

An internet connection is needed for the first installation and for missing downloads. It includes verified x64 copies of Python 3.12 and uv. It starts its own Python directly and creates the virtual environment locally. It downloads project dependencies and models during setup. It downloads the Microsoft Visual C++ x64 runtime if needed. No preinstalled Python, uv, Git, PowerShell or CUDA Toolkit is required to run Setup. Allow room for several GB of downloads and a second copy of the environment during dependency changes or repair.

| Location | Purpose |
| --- | --- |
| `%ProgramFiles%\Abogen` | Program, virtual environment, private tools and installation.json |
| `%ProgramData%\Abogen\downloads` | Machine-wide uv package cache and verified FFmpeg archive |
| `%ProgramData%\Abogen\models\Kokoro-82M` | Shared Kokoro model, configuration and 54 voices |
| `%LOCALAPPDATA%\Abogen` | Settings, uploads, queue, logs, cache and output |
| `%LOCALAPPDATA%\ChapterReview` | Browser preference and saved reviews |
| `HKLM\Software\Abogen` | Program path, manifest path and Git revision |

Each launcher creates its working folders on first use. The machine manifest contains no per-user paths. Setup runs the app checks in a temporary profile and leaves existing profiles alone. It does not migrate earlier installations or copy sessions.

Use **Start → Abogen → Abogen storage folders** to change the current account’s cache and output locations. Defaults are `%LOCALAPPDATA%\Abogen\cache` and `%LOCALAPPDATA%\Abogen\output`. Preferences are stored in `%LOCALAPPDATA%\Abogen\settings\storage.json`. Restart Abogen to apply changes. Existing books and caches stay in place.

Setup downloads ordinary files from a fixed Kokoro revision and checks each SHA-256 digest. Repair reuses verified files. The installed engine reads these files directly, independent of each user’s Hugging Face cache. Shared model files are read-only for standard users. The English spaCy model is installed with the shared Python environment.

## Installation progress and local ports

The wizard shows the current operation and a scrolling list of recent messages. Package and model operations report elapsed time every 15 seconds, even when a download is quiet. The full output stays in `%ProgramFiles%\Abogen\logs\setup.log`.

Before installing packages and again before finishing, Setup checks both local TCP ports. If either is unavailable, it stops and identifies the affected app and address. If verification fails, Setup rolls back the program and Python environment changes. Setup never stops a process just because it holds a port.

## Shortcuts

The public desktop and the common Abogen Start menu folder each contain four start and stop shortcuts. The Start menu also offers storage preferences. All run through pythonw without a console. The apps share an environment and can run independently.

- **Start Abogen** starts the server in the background. Open [Abogen](http://127.0.0.1:37847/) from your bookmark when ready. Clicking the shortcut again leaves the running server and browser alone.
- **Start ChapterReview** opens [ChapterReview](http://127.0.0.1:42763/) with a remembered browser choice when Firefox or Chrome is available. Clicking the shortcut again reopens the page.

Stop Abogen and Stop ChapterReview each request an orderly shutdown. Check for unsaved edits when a review is open. Force stop is limited to the selected server and its worker processes. It can interrupt a conversion. Closing the browser does not stop either server.

Setup verifies and reuses a private FFmpeg and ffprobe pair with Opus, MP3, AAC and FLAC support. The launcher uses this pair without probing WinGet links or changing the system PATH.

## Updating, repairing and uninstalling

Run the new installer over the current installation. Setup detects the existing machine registration automatically.

Setup and Uninstall identify each running server. For **[S09]**, use **Stop Abogen**. For **[S10]**, save your review and use **Stop ChapterReview**. If both appear, stop both servers. Click **Retry** to check again.

| Mode | Behavior |
| --- | --- |
| Fresh install | Runs automatically on an unregistered machine and creates the environment. |
| Update (default) | Checks the installed packages offline against the new requirements and CPU or CUDA selection. If satisfied, replaces application files and runs verification without reinstalling packages. When package changes are required, uv updates a working copy of the environment. A missing or incompatible runtime triggers a rebuild. |
| Repair | Rebuilds Python and its environment, replaces application code and verifies the shared models and FFmpeg files. Choose this if files are damaged or an update fails validation. |

Setup still extracts its temporary bootstrap executables and runs the port and application checks in every mode. A normal code-only update logs **All dependencies satisfied. Keeping the existing environment.**

The shared download cache survives updates, repairs and uninstall. It can occupy several GB. To reclaim space, an administrator can delete only `%ProgramData%\Abogen\downloads` while Setup is closed. Future installations may download those packages again. The first update from an older installer can reuse a working environment, but older installers did not retain a package cache. A repair or a new dependency can therefore still require downloads.

See `%ProgramFiles%\Abogen\logs\setup.log` for dependency installation details. Startup logs are in `%LOCALAPPDATA%\Abogen\logs`.

Windows Installed apps removes program files, the shared Kokoro installation, registration and common shortcuts. All user settings, reviews, caches, finished audiobooks, uploads and queue history are retained. Keep personal files outside the managed app, tools and venv folders.

## Build from the fork

On the build PC use Git, PowerShell 7, Windows tar.exe and Inno Setup 7. The build caches the pinned Python and uv archives in `dist\downloads` in the checkout. It verifies both SHA-256 hashes on every build and downloads missing or damaged archives. From a clean checkout of kt-dev run `pwsh.exe -NoProfile -File .\windows\build.ps1`. Supply `-Compiler` with the full ISCC.exe path for a custom compiler installation. The script packages the committed application, plugins, ChapterReview and launchers and produces `dist\Abogen-Setup.exe`. The installer verifies the source archive against the build checksum. Builds are unsigned.

The older windows/epub3 snapshot builder is not used for this distribution.

## Setup diagnostics

The first line of a setup failure identifies the failed step. The log at `%ProgramFiles%\Abogen\logs\setup.log` includes the build revision, subprocess output and any Python traceback. Copy it before retrying if you want to preserve the error.

| Code | Operation |
| --- | --- |
| S00 | Fixed machine install location |
| S01–S04 | Log creation and Microsoft Visual C++ runtime |
| S05–S08 | Unpacking Python, uv and the application, then launching Python |
| P01–P05 | Python version, archive integrity, setup arguments, directory and disk checks |
| P06 / P07 | Abogen port 37847 / ChapterReview port 42763 |
| P08–P13 | uv verification, file replacement and Python environment creation |
| P14 / P15 | Package installation / dependency checks |
| P16 / P17 | Installation metadata / starting the application checks |
| P18 | Shared model and cache folder permissions |
| P19 | Offline package check for an update |
| V01–V08 | Imports, device, FFmpeg, spaCy, review server, Kokoro, voice and web interface |
| V09 | Download and verify shared Kokoro files before V06 |

For P06 and P07, `-INUSE` means another program holds the port. Close that program and retry. `-DENIED` means Windows denied access, which can indicate an exclusive listener or a reserved port. `-BIND` includes the unexpected socket error. If both ports fail, `PORTS` lists both diagnoses.

For example, `P14-DNS` means a host name could not be resolved while installing dependencies. `P14-TLS` identifies a certificate error at the same step. An exit code without a specific cause preserves the last diagnostic line.
