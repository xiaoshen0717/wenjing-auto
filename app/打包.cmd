@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo [1/4] syntax check
python -c "import py_compile; py_compile.compile('wj_gui.py', doraise=True)" || goto :err

echo [2/4] pyinstaller build
rem pywebview 靠 pythonnet(clr) 加载 WebView2；pythonnet 自带一个 PyInstaller hook
python -c "import pythonnet,os,sys;p=os.path.join(os.path.dirname(pythonnet.__file__),'_pyinstaller');open('build_hooks.txt','w').write(p)" || goto :err
set /p PYHOOKS=<build_hooks.txt
del /q build_hooks.txt >nul 2>nul

python -m PyInstaller --noconfirm --onedir --windowed --name wenjing --icon app.ico --add-data "app.ico;." --hidden-import wj_web --hidden-import wj_taskview --hidden-import wj_browser --hidden-import wj_webview --hidden-import wj_cdp --hidden-import wj_player --hidden-import webview --hidden-import webview.platforms.edgechromium --hidden-import webview.platforms.winforms --hidden-import clr --collect-all webview --collect-all pythonnet --additional-hooks-dir "%PYHOOKS%" --distpath dist --workpath build wj_gui.py || goto :err

echo [3/4] place output
rem 注意：绝不能整目录删除 —— data\ 里放的是账号和日志，删了就等于把用户数据清了。
if not exist "dist\文旌课堂助手" mkdir "dist\文旌课堂助手"
if exist "dist\文旌课堂助手\_internal" rd /s /q "dist\文旌课堂助手\_internal"
if exist "dist\文旌课堂助手\文旌课堂助手.exe" del /q "dist\文旌课堂助手\文旌课堂助手.exe"
if exist "dist\文旌课堂助手\data" (
    if not exist "dist\data-backup" mkdir "dist\data-backup"
    xcopy /e /i /y /q "dist\文旌课堂助手\data" "dist\data-backup" >nul
)
copy /y "dist\wenjing\wenjing.exe" "dist\文旌课堂助手\文旌课堂助手.exe" >nul
xcopy /e /i /y /q "dist\wenjing\_internal" "dist\文旌课堂助手\_internal" >nul
rd /s /q "dist\wenjing"

echo [4/4] done
echo   exe: %cd%\dist\文旌课堂助手\文旌课堂助手.exe
exit /b 0

:err
echo.
echo *** build failed, see log above ***
exit /b 1
