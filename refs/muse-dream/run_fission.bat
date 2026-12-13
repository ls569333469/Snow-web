@echo off
chcp 936 >nul
setlocal
cd /d "%~dp0"
set PYTHONIOENCODING=gbk
title Muse 裂变子号注册

if not "%~1"=="" (
    python run_fission.py %*
    goto :done
)

echo ============================================
echo   Muse 裂变子号注册
echo   输入指定邀请码：直接给该邀请码注册子号
echo   直接回车：自动注册主号 + 30 子号无限循环
echo   Ctrl+C 或关掉黑窗口即停
echo ============================================
echo.

set "CODE="
set /p CODE=请输入指定邀请码（多个用逗号分隔，直接回车走自动主号模式）: 
if defined CODE set "CODE=%CODE:"=%"
if not defined CODE (
    python run_fission.py
    goto :done
)

set "SUBS="
set /p SUBS=请输入目标子号数量（回车默认 30）: 
if not defined SUBS set SUBS=30

echo.
echo === 开始为邀请码 %CODE% 注册 %SUBS% 个子号 ===
echo.
python run_fission.py --code "%CODE%" --subs %SUBS%

:done
echo.
echo 已停止。所有账号在 accounts_hk.json，裂变记录在 accounts_fission.json
pause
