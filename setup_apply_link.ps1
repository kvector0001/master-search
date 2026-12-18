# Master Search - register the mastersearch:// link for this Windows user (no admin needed).
# The jobs page's "Apply now" button opens mastersearch://apply/<candidate>; Edge asks first, then
# apply_link.py runs the apply for that candidate. The link goes to Python directly (no batch file).
# Undo: Remove-Item -Recurse HKCU:\Software\Classes\mastersearch
$py = Join-Path $env:LOCALAPPDATA 'MasterSearch\venv\Scripts\python.exe'
$script = Join-Path $PSScriptRoot 'apply_link.py'
$key = 'HKCU:\Software\Classes\mastersearch'
New-Item -Path "$key\shell\open\command" -Force | Out-Null
Set-ItemProperty -Path $key -Name '(default)' -Value 'URL:Master Search'
Set-ItemProperty -Path $key -Name 'URL Protocol' -Value ''
Set-ItemProperty -Path "$key\shell\open\command" -Name '(default)' -Value "`"$py`" `"$script`" `"%1`""
Write-Host "Registered mastersearch:// -> $py $script"
