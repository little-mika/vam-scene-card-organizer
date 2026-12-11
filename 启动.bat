@echo off
rem VaM Scene Card Organizer v6 launcher. Close this window to stop the server.
cd /d "%~dp0"
title VaM Server - close this window to stop
set "PYEXE="
if exist python_path.txt (
  set /p PYEXE=<python_path.txt
  goto RUN
)
py -3 -c "print(1)" >nul 2>nul
if not errorlevel 1 (set "PYEXE=py -3"& goto RUN)
python -c "print(1)" >nul 2>nul
if not errorlevel 1 (set "PYEXE=python"& goto RUN)
if exist "C:\Users\Lenovo\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" set "PYEXE=C:\Users\Lenovo\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if not defined PYEXE (echo [ERROR] Python 3 not found. Create python_path.txt with full path to python.exe.& pause& exit /b 1)
:RUN
del port.txt >nul 2>nul
echo Starting VaM server... keep this window open. Closing it stops the server.
netstat -ano | findstr ":8771" >nul 2>nul && echo [NOTE] 8771 busy, server will pick another free port.
netstat -ano | findstr ":8772" >nul 2>nul && echo [NOTE] 8772 busy.
netstat -ano | findstr ":8773" >nul 2>nul && echo [NOTE] 8773 busy.
(
echo @echo off
echo set "P="
echo for %%%%i in ^(1,1,60^) do ^(
echo   if not defined P if exist "%~dp0port.txt" set /p P=^<"%~dp0port.txt"
echo   if defined P goto OPEN
echo   ping -n 2 127.0.0.1 ^>nul
echo ^)
echo :OPEN
echo if defined P start "" "C:\Program Files ^(x86^)\Microsoft\Edge\Application\msedge.exe" http://127.0.0.1:!P!/
) > "%~dp0vam_open.cmd"
start "" /min cmd /v:on /c "%~dp0vam_open.cmd"
"%PYEXE%" vam_server_v3.py
del port.txt >nul 2>nul
del vam_open.cmd >nul 2>nul
echo Server stopped.
pause
