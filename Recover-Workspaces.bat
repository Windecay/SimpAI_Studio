@echo off
setlocal
set "STUDIO=%~dp0"
set "PYTHON="
for %%P in ("%STUDIO%..\python_embeded\python.exe" "%STUDIO%python_embeded\python.exe" "%STUDIO%..\python_embedded\python.exe") do (
    if not defined PYTHON if exist "%%~fP" set "PYTHON=%%~fP"
)
if not defined PYTHON (
    echo Studio's bundled Python was not found. Put this file in the SimpAI_Studio folder.
    pause
    exit /b 2
)
pushd "%STUDIO%" || exit /b 2
"%PYTHON%" -s entry_without_update.py --workspace-recovery guided
set "RESULT=%ERRORLEVEL%"
popd
pause
exit /b %RESULT%
