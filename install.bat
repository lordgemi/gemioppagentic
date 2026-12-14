@echo off
rem Double-click to install or repair GemiOppagentic (see install.ps1).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
pause
