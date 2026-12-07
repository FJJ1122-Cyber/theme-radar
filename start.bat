@echo off
rem Theme Radar - local launcher (port 3211)
setlocal
cd /d "%~dp0"
if "%PORT%"=="" set PORT=3211
start "" "http://127.0.0.1:%PORT%/"
where node >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Node.js not found. Please install Node.js 18+ and add it to PATH.
  pause
  exit /b 1
)
node "%~dp0serve.js"
