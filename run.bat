@echo off
cd /d "%~dp0"
rem ---- settings (remove "rem" to change) ----
rem set PORT=8000
rem set ANYCASTER_KEEP_MINUTES=30
rem set ANYCASTER_MAX_UPLOAD_MB=300
rem set ANYCASTER_MAX_OCR_PAGES=300
python\python.exe serve.py
pause
