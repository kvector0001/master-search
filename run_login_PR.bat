@echo off
rem Master Search - sign PR in (or check his sign-in) on Naukri, iimjobs and Hirist, in his own Edge profile.
rem A window opens for each site: sign in by hand (Google sign-in is fine), then close that Edge window.
rem No password is stored or typed by the tool.
setlocal
cd /d "%~dp0"
set PY=%LOCALAPPDATA%\MasterSearch\venv\Scripts\python.exe
title Master Search - sign in PR
echo Close any Edge window the tool opened before, then press a key.
pause
echo.
echo 1 of 3: Naukri. Sign in in the Edge window, then CLOSE that window.
"%PY%" -m jobhunter login PR-MS naukri
echo.
echo 2 of 3: iimjobs. Sign in in the Edge window, then CLOSE that window.
"%PY%" -m jobhunter login PR-MS iimjobs
echo.
echo 3 of 3: Hirist. Sign in in the Edge window, then CLOSE that window.
"%PY%" -m jobhunter login PR-MS hirist
echo.
echo DONE. PR is signed in; the tool reuses this from now on.
pause
endlocal
