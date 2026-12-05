@echo off
chcp 65001 >nul
cd /d "%~dp0"
title LawScope
if not exist ".venv\Scripts\lawscope.exe" (
  echo [오류] .venv\Scripts\lawscope.exe 가 없습니다. 개발 환경 설치가 필요합니다.
  pause
  exit /b 1
)
echo LawScope 웹 화면을 엽니다. 잠시 후 브라우저가 열립니다.
echo 이 창을 닫으면 LawScope가 종료됩니다.
echo.
".venv\Scripts\lawscope.exe" web
echo.
echo LawScope가 종료되었습니다.
pause
