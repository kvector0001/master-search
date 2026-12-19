@echo off
rem Master Search - apply on Naukri, iimjobs and Hirist to the jobs picked on each jobs page.
rem Started by Windows Task Scheduler ("Master Search - apply", 19:00). Safe to double-click too.
rem Only jobs in the apply list saved from the page; at most daily_apply_cap a day per site; stops on any CAPTCHA.
rem Log: %LOCALAPPDATA%\MasterSearch\logs\apply_<date>.log
setlocal
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONDONTWRITEBYTECODE=1
rem Unbuffered: the log shows how far a run got, even if it is stopped.
set PYTHONUNBUFFERED=1
set LOGS=%LOCALAPPDATA%\MasterSearch\logs
if not exist "%LOGS%" mkdir "%LOGS%"
for /f %%d in ('call "%LOCALAPPDATA%\MasterSearch\venv\Scripts\python.exe" -c "import datetime;print(datetime.date.today())"') do set TODAY=%%d
echo ==== %DATE% %TIME% start >> "%LOGS%\apply_%TODAY%.log"
"%LOCALAPPDATA%\MasterSearch\venv\Scripts\python.exe" -m jobhunter apply >> "%LOGS%\apply_%TODAY%.log" 2>&1
set RC=%ERRORLEVEL%
rem Update the PIN-locked phone site (skipped with a note if publish_pins.env is missing).
"%LOCALAPPDATA%\MasterSearch\venv\Scripts\python.exe" -m jobhunter publish >> "%LOGS%\apply_%TODAY%.log" 2>&1
echo ==== %DATE% %TIME% end (exit %RC%) >> "%LOGS%\apply_%TODAY%.log"
endlocal
