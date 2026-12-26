@echo off
setlocal
cd /d "%~dp0"
set PYVER=3.13.17
set PYSHA=9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38
set NAME=python-%PYVER%-embed-amd64.zip
set URL=https://www.python.org/ftp/python/%PYVER%/%NAME%
set OUT=%~dp0anycaster-portable
set DL=%~dp0download

if /i "%~1"=="update" goto update
if not "%~1"=="" (
  echo Usage: setup.bat  or  setup.bat update
  goto fail
)
if exist "%OUT%" (
  echo [STOP] Folder already exists: "%OUT%"
  echo        To replace only the application, run: setup.bat update
  echo        To rebuild everything, delete the folder and run setup.bat again.
  goto fail
)
if not exist "%DL%" mkdir "%DL%"

echo [1/2] Downloading Python %PYVER% embeddable package from python.org
if exist "%DL%\%NAME%" goto check
curl.exe -fL --retry 2 -o "%DL%\%NAME%" "%URL%"
if errorlevel 1 powershell -NoProfile -Command "[Net.ServicePointManager]::SecurityProtocol='Tls12'; Invoke-WebRequest -UseBasicParsing '%URL%' -OutFile '%DL%\%NAME%'"
if not exist "%DL%\%NAME%" (
  echo [STOP] Download failed. Open this URL in a browser and save the file into the "download" folder:
  echo        %URL%
  goto fail
)
:check
certutil -hashfile "%DL%\%NAME%" SHA256 | findstr /i "%PYSHA%" >nul
if errorlevel 1 (
  echo [STOP] The Python file is broken or modified. Delete the "download" folder and try again.
  goto fail
)
mkdir "%OUT%\python"
tar.exe -xf "%DL%\%NAME%" -C "%OUT%\python"
if errorlevel 1 powershell -NoProfile -Command "Expand-Archive -Force '%DL%\%NAME%' '%OUT%\python'"

echo [2/2] Building the environment
"%OUT%\python\python.exe" "%~dp0setup.py" "%OUT%" "%DL%"
if errorlevel 1 goto fail
echo.
pause
exit /b 0

:update
if not exist "%OUT%\python\python.exe" (
  echo [STOP] Environment not found. Run setup.bat first.
  goto fail
)
"%OUT%\python\python.exe" -V | findstr /e /c:"Python %PYVER%" >nul
if errorlevel 1 (
  echo [STOP] The Python version has changed. Delete the anycaster-portable folder and run setup.bat again.
  goto fail
)
echo Updating the application
"%OUT%\python\python.exe" "%~dp0setup.py" "%OUT%" "%DL%" update
if errorlevel 1 goto fail
echo.
pause
exit /b 0

:fail
echo.
pause
exit /b 1
