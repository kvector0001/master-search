@echo off
rem Master Search - daily search for all active candidates.
rem Started by Windows Task Scheduler ("Master Search - collect", 07:00). Safe to double-click too.
rem Reads company sites, remote boards and Naukri, then rebuilds each candidate's jobs.html.
rem Then (22 Dec 2026) applies to the auto-picked jobs on Naukri, iimjobs and Hirist (up to
rem apply.auto_pick.per_day a site per person; their own log: apply_<date>.log).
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
title Master Search - collecting jobs (leave Edge windows alone)
if not exist "%PY%" (
  echo FAILED TO START: Python for Master Search not found at %PY%
  goto :done
)
for /f %%d in ('call "%PY%" -c "import datetime;print(datetime.date.today())"') do set TODAY=%%d
set LOG=%LOGS%\collect_%TODAY%.log
echo ==== %DATE% %TIME% start >> "%LOG%"
echo Master Search - collecting jobs. Started %TIME%. Takes about 15-20 minutes.
echo Please leave the Edge windows that open alone; they close by themselves.
echo Log: %LOG%
echo.
"%PY%" -m jobhunter --log "%LOG%" collect
set RC=%ERRORLEVEL%
if "%RC%"=="0" (
  echo.
  echo Applying to the auto-picked jobs now: 1-3 minute gaps between applications.
  title Master Search - applying to auto-picked jobs - leave Edge windows alone
  "%PY%" -m jobhunter --log "%LOGS%\apply_%TODAY%.log" apply
  echo Easy-apply: up to 5 jobs a person from the sites' own matches (PR: iimjobs, Hirist; Vector: iimjobs).
  "%PY%" -m jobhunter --log "%LOGS%\apply_%TODAY%.log" easyapply
  echo Naukri profile: headline touch, CV re-upload, recruiter actions, application status, job invites.
  "%PY%" -m jobhunter --log "%LOGS%\apply_%TODAY%.log" profile
)
rem freehire skills fit for everyone with a key (badge on the cards; 1 Jan 2027).
"%PY%" -m jobhunter --log "%LOG%" fitcheck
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
