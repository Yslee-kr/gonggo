@echo off
cd /d "%~dp0"
if not exist ".github\workflows" mkdir ".github\workflows"
move /y collect.yml ".github\workflows\collect.yml"
git add -A
git commit -m "add GitHub Actions workflow"
git push
echo.
echo Done. Press any key to close.
pause >nul
