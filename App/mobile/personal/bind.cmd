@echo off
setlocal
set "RUNTIME=%~dp0..\lab\clean15\Scripts\pythonw.exe"
set "APP=%~dp0PhoneBinding\App\mobile\personal\pair.py"
if not exist "%RUNTIME%" goto missing
if not exist "%APP%" goto missing
pushd "%~dp0"
"%RUNTIME%" -I -B -X utf8 "%APP%"
popd
exit /b
:missing
echo Run on the PC with the original Xiaoji owner launcher. Keep the delivery beside lab.
pause
exit /b 2
