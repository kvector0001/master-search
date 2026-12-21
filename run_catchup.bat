@echo off
rem Master Search - CATCH-UP search: jobs posted in the last 30 days, for all active candidates.
rem Double-click when needed (not scheduled). Heavier than the daily run: 3 Naukri pages a search, 60 full ads.
rem Reads company sites, remote boards and Naukri, then rebuilds each candidate's jobs.html.
rem Shows its progress in this window and writes the same to the log:
rem   %LOCALAPPDATA%\MasterSearch\logs\collect_<date>.log
setlocal
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONDONTWRITEBYTECODE=1
rem Unbuffered: the window and the log show how far a run got, even if it is stopped.
set PYTHONUNBUFFERED=1
set PY=%LOCALAPPDATA%\MasterSearch\venv\Scripts\python.exe
set LOGS=%LOCALAPPDATA%\MasterSearch\logs
if not exist "%LOGS%" mkdir "%LOGS%"
title Master Search - 30-day catch-up (leave Edge windows alone)
if not exist "%PY%" (
  echo FAILED TO START: Python for Master Search not found at %PY%
  goto :done
)
for /f %%d in ('call "%PY%" -c "import datetime;print(datetime.date.today())"') do set TODAY=%%d
set LOG=%LOGS%\collect_%TODAY%.log
echo ==== %DATE% %TIME% start (30-day catch-up) >> "%LOG%"
echo Master Search - 30-day catch-up. Started %TIME%. Takes about 45-75 minutes.
echo Please leave the Edge windows that open alone; they close by themselves.
echo Log: %LOG%
echo.
"%PY%" -m jobhunter --log "%LOG%" collect --all --days 30
set RC=%ERRORLEVEL%
rem Update the PIN-locked phone site (skipped with a note if publish_pins.env is missing).
"%PY%" -m jobhunter --log "%LOG%" publish
echo ==== %DATE% %TIME% end (exit %RC%) >> "%LOG%"
echo.
if "%RC%"=="0" (
  echo DONE at %TIME%. Anything that failed is listed above under "Not read, check by hand",
  echo and in the Sources box at the top of each jobs page.
) else (
  echo THE RUN FAILED (exit %RC%^). See the error above, or the log: %LOG%
)
:done
rem Keeps the window open 5 minutes to read (any key closes it); a scheduled run just waits.
timeout /t 300
endlocal
