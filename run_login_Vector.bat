@echo off
rem Master Search - sign Vector in once to Naukri and iimjobs, in his own Edge profile.
rem A window opens for each site: sign in by hand (Google sign-in is fine), then close that Edge window.
rem No password is stored or typed by the tool.
setlocal
cd /d "%~dp0"
set PY=%LOCALAPPDATA%\MasterSearch\venv\Scripts\python.exe
title Master Search - sign in Vector
echo Close any Edge window the tool opened before, then press a key.
pause
echo.
echo 1 of 2: Naukri. Sign in in the Edge window, then CLOSE that window.
"%PY%" -m jobhunter login Vector-MS naukri
echo.
echo 2 of 2: iimjobs. Sign in in the Edge window, then CLOSE that window.
"%PY%" -m jobhunter login Vector-MS iimjobs
echo.
echo DONE. Vector is signed in; the tool reuses this from now on.
pause
endlocal
