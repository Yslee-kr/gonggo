# One-time setup for gonggo (run via setup.bat). Log: setup.log in this folder.
$ErrorActionPreference = 'Continue'
$D = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $D
$log = Join-Path $D 'setup.log'
Set-Content -Path $log -Value '' -Encoding UTF8
function L($m) { $line = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $m; Write-Host $line; Add-Content -Path $log -Value $line -Encoding UTF8 }
function Stop-Setup($m) { L ('ERROR ' + $m); Read-Host 'Press Enter to close'; exit 1 }
L 'setup start'

# 1. Python
function Find-Py {
  $c = @()
  $c += Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | ForEach-Object FullName
  $c += Get-ChildItem "C:\Program Files\Python3*\python.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | ForEach-Object FullName
  foreach ($p in $c) { if (Test-Path $p) { return $p } }
  if (Get-Command py -ErrorAction SilentlyContinue) {
    $p = (& py -3 -c "import sys;print(sys.executable)" 2>$null)
    if ($p -and (Test-Path $p.Trim())) { return $p.Trim() }
  }
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if ($cmd -and $cmd.Source -notlike '*WindowsApps*') { return $cmd.Source }
  return $null
}
$py = Find-Py
if (-not $py) {
  L 'Python not found. Installing Python 3.12 for this user with winget (answer Y if asked to agree).'
  winget install -e --id Python.Python.3.12 --scope user
  $py = Find-Py
}
if (-not $py) { Stop-Setup 'Python is not available. Install Python 3 from python.org and run setup.bat again.' }
L "python: $py"
& $py -m pip install --user --upgrade requests beautifulsoup4 lxml 2>&1 | Select-Object -Last 2 | ForEach-Object { L "$_" }
$chk = (& $py -c "import requests,bs4,lxml;print('imports ok')" 2>&1)
L "$chk"
if ("$chk" -notmatch 'imports ok') { Stop-Setup 'Python packages could not be installed.' }

# 2. Git: first push (a GitHub sign-in window may open - sign in as Yslee-kr)
$git = 'C:\Program Files\Git\cmd\git.exe'
if (-not (Test-Path $git)) { $g = Get-Command git -ErrorAction SilentlyContinue; if ($g) { $git = $g.Source } else { Stop-Setup 'Git not found.' } }
L "git: $git"
if (-not (Test-Path (Join-Path $D '.git'))) {
  & $git init 2>&1 | ForEach-Object { L "$_" }
  & $git checkout -b main 2>&1 | ForEach-Object { L "$_" }
  & $git remote add origin https://github.com/Yslee-kr/gonggo.git 2>&1 | ForEach-Object { L "$_" }
}
& $git config user.name 'Yslee-kr'
& $git config user.email 'Yslee-kr@users.noreply.github.com'
& $git add -A 2>&1 | ForEach-Object { L "$_" }
& $git commit -m 'initial files' 2>&1 | Select-Object -Last 2 | ForEach-Object { L "$_" }
& $git push -u origin main --force 2>&1 | ForEach-Object { L "$_" }
if ($LASTEXITCODE -ne 0) { Stop-Setup 'git push failed (GitHub sign-in needed?). Run setup.bat again after signing in.' }
L 'git push ok'

# 3. Task Scheduler: daily 11:00 and 18:00
$pyw = Join-Path (Split-Path $py) 'pythonw.exe'
if (-not (Test-Path $pyw)) { $pyw = $py }
$act = New-ScheduledTaskAction -Execute $pyw -Argument ('"' + (Join-Path $D 'run_update.py') + '"') -WorkingDirectory $D
$trg = @((New-ScheduledTaskTrigger -Daily -At '11:00'), (New-ScheduledTaskTrigger -Daily -At '18:00'))
$set = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 3) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'gonggo-update' -Action $act -Trigger $trg -Settings $set -Description 'JobKorea collect -> GitHub Yslee-kr/gonggo' -Force | Out-Null
$t = Get-ScheduledTask -TaskName 'gonggo-update' -ErrorAction SilentlyContinue
if (-not $t) { Stop-Setup 'Task Scheduler registration failed.' }
L 'scheduled task gonggo-update registered (11:00, 18:00)'

# 4. First collection now (about 1 hour, runs in the background; progress in run.log)
Start-ScheduledTask -TaskName 'gonggo-update'
L 'first collection started'
L 'setup done'
Read-Host 'Setup finished. Press Enter to close'
