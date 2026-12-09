@echo off
chcp 65001 >nul
cd /d "%~dp0"
setlocal

rem Create a desktop shortcut that launches 文旌课堂.cmd
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=(New-Object -ComObject WScript.Shell); $d=[Environment]::GetFolderPath('Desktop'); $l=$s.CreateShortcut((Join-Path $d '文旌课堂.lnk')); $l.TargetPath='%~dp0文旌课堂.cmd'; $l.WorkingDirectory='%~dp0'; $l.IconLocation='%SystemRoot%\System32\shell32.dll,13'; $l.Description='文旌课堂 账号与进度工具'; $l.Save(); Write-Host ('  OK -> ' + (Join-Path $d '文旌课堂.lnk'))"

echo.
echo   Desktop shortcut created. Double-click "文旌课堂" on your desktop.
echo.
pause
endlocal
exit /b 0
