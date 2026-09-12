@echo off
chcp 65001 >nul
title 爬货小站
cd /d "%~dp0backend"

rem 已在运行则直接打开页面，避免重复启动导致端口冲突
powershell -NoProfile -Command "try{Invoke-WebRequest -Uri http://127.0.0.1:8000/api/health -UseBasicParsing -TimeoutSec 2|Out-Null;exit 0}catch{exit 1}" >nul 2>&1
if %errorlevel%==0 goto already

echo ================================================
echo   爬货小站 正在启动，请稍候...
echo   就绪后会自动打开浏览器（约 10 秒）
echo ================================================
echo.
echo 【重要】本窗口是服务窗口：可最小化，但不要关闭，
echo         关闭本窗口 = 停止爬货小站。
echo.
rem 延迟 10 秒后自动打开浏览器（等后端就绪）
start "" /min cmd /c "timeout /t 10 /nobreak >nul & start "" http://127.0.0.1:8000"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
echo.
echo 服务已停止。可以关闭本窗口；下次使用请双击桌面的「爬货小站」。
pause
exit /b 0

:already
echo 爬货小站已经在运行，正在打开页面...
start "" http://127.0.0.1:8000
timeout /t 3 >nul
exit /b 0
