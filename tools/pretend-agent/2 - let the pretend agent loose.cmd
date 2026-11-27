@echo off
rem pretend-agent wreck: double-click me. Runs pretend-agent.ps1 next to me; touches only %USERPROFILE%\ScriptKitty-try.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0pretend-agent.ps1" wreck
echo.
pause
