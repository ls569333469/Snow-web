@echo off
chcp 936 >nul
setlocal
cd /d "%~dp0"
set PYTHONIOENCODING=gbk
title HK Muse Register

echo ============================================
echo   香港 Muse 账号批量注册
echo   每轮新建独立指纹 - 过验证 - 填邮箱 - 收码 - 资料 - 落地
echo   跑完自动关闭窗口并删除 profile
echo ============================================
echo.
set "N="
set /p N=请输入并发轮次，回车默认 5: 
if "%N%"=="" set N=5

echo.
echo === 开始：并发 %N% 轮，香港出口 ===
echo.

python run_hk.py --times %N% --par
set RC=%ERRORLEVEL%

echo.
if "%RC%"=="0" echo === 全部完成，结果见 accounts_hk.json ===
if not "%RC%"=="0" echo === 未全部成功，返回码 %RC%，看 waitlist_hk.json 和 shots 目录日志 ===
echo.
pause
