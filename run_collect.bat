@echo off
rem Master Search - daily search for all active candidates.
rem Started by Windows Task Scheduler ("Master Search - collect", 08:00). Safe to double-click too.
rem Reads company sites, remote boards and Naukri, then rebuilds each candidate's jobs.html.
rem Log: %LOCALAPPDATA%\MasterSearch\logs\collect_<date>.log
setlocal
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONDONTWRITEBYTECODE=1
rem Unbuffered: the log shows how far a run got, even if it is stopped.
set PYTHONUNBUFFERED=1
set LOGS=%LOCALAPPDATA%\MasterSearch\logs
if not exist "%LOGS%" mkdir "%LOGS%"
for /f %%d in ('call "%LOCALAPPDATA%\MasterSearch\venv\Scripts\python.exe" -c "import datetime;print(datetime.date.today())"') do set TODAY=%%d
echo ==== %DATE% %TIME% start >> "%LOGS%\collect_%TODAY%.log"
"%LOCALAPPDATA%\MasterSearch\venv\Scripts\python.exe" -m jobhunter collect >> "%LOGS%\collect_%TODAY%.log" 2>&1
set RC=%ERRORLEVEL%
rem Update the PIN-locked phone site (skipped with a note if publish_pins.env is missing).
"%LOCALAPPDATA%\MasterSearch\venv\Scripts\python.exe" -m jobhunter publish >> "%LOGS%\collect_%TODAY%.log" 2>&1
echo ==== %DATE% %TIME% end (exit %RC%) >> "%LOGS%\collect_%TODAY%.log"
endlocal
