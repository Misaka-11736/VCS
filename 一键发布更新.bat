@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   VCS 一键发布热更新 (自动递增版本号并推送)
echo ============================================
set /p NOTES=请输入本次更新说明(直接回车使用默认文案): 
if "%NOTES%"=="" (
    python publish_update.py
) else (
    python publish_update.py --notes "%NOTES%"
)
echo.
pause
