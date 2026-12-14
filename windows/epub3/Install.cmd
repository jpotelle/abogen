@echo off
setlocal
title Abogen EPUB 3 Setup
echo Abogen EPUB 3 - fresh Windows installation (Opus default)
echo.
if not exist "%~dp0setup\install.py" (
  echo Extract all files from the ZIP before running Install.cmd.
  goto failed
)
if not exist "%~dp0setup\source.zip" (
  echo Extract the complete ZIP and leave setup\source.zip intact.
  goto failed
)
where.exe uv.exe >nul 2>&1
if errorlevel 1 if exist "%USERPROFILE%\.local\bin\uv.exe" set "PATH=%USERPROFILE%\.local\bin;%PATH%"
where.exe uv.exe >nul 2>&1
if errorlevel 1 (
  echo uv.exe was not found. Check your uv installation and PATH.
  goto failed
)
uv.exe --no-config run --no-project --python 3.12 -- python -I -u "%~dp0setup\install.py"
if errorlevel 1 goto failed
echo.
pause
exit /b 0
:failed
echo.
echo Installation did not complete. Leave this window open to review the error.
pause
exit /b 1
