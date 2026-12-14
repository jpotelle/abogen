# Abogen EPUB 3 for Windows

This directory builds the fresh installer for the `kt-dev` branch. It uses
port 8808 and defaults to Opus. It includes the fixes for duplicate
chapter narration and visible FFmpeg windows, plus editable copies of
completed jobs and per-job audio formats.

## Build

From the root of a clean Git checkout of `kt-dev`, run the following
command with Git and uv available.

```console
uv run --no-project --python 3.12 python windows/epub3/build.py
```

Extract `dist/Abogen-EPUB3-Setup-8808.zip` and run the extracted
`Install.cmd`. See [the installation guide](README.txt) for prerequisites
and startup instructions. Keep an existing installation in place if it
already works. Setup refuses to overwrite it.

## Source verification

The build packages the application and plugins from Git HEAD. The installer
scripts come from this directory. The package excludes job data, settings,
logs and the development environment.

The base commit in `setup/install.py` identifies the EPUB 3 source revision
used by the Windows launcher and local updates. The SHA-256 digest identifies
the complete application including the changes on this branch. Both the
build and the installer verify it. After changing bundled source, review the
new file set and update the digest before building the next installer.
