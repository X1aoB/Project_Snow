@echo off
setlocal DisableDelayedExpansion
where node.exe >nul 2>&1
if errorlevel 1 (
  echo Node.js 20+ is required to preview this site.
  pause
  exit /b 1
)
if "%~1"=="" (
  node.exe "%~dp0server.mjs" --open
) else (
  node.exe "%~dp0server.mjs" --open --android-dir "%~f1"
)
if errorlevel 1 pause
