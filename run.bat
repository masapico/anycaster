@echo off
cd /d "%~dp0"
rem ---- settings (remove "rem" to change) ----
rem set PORT=8000
rem set ANYCASTER_KEEP_MINUTES=30
rem set ANYCASTER_LOG_MONTHS=12
rem set ANYCASTER_MAX_UPLOAD_MB=300
rem set ANYCASTER_MAX_OCR_PAGES=300
if exist python\python.exe goto start
if exist anycaster-portable\run.bat (
  call anycaster-portable\run.bat
  exit /b
)
echo [STOP] Environment not found. Run setup.bat first.
pause
exit /b 1
:start
python\python.exe serve.py
pause
