@echo off
setlocal
cd /d "%~dp0"
set "POSE_PYTHON=python"
if exist "..\python_embeded\python.exe" set "POSE_PYTHON=%~dp0..\python_embeded\python.exe"
if exist "python_embeded\python.exe" set "POSE_PYTHON=%~dp0python_embeded\python.exe"
"%POSE_PYTHON%" -X utf8 tools\pose_review_workbench.py --project-selection --open %*
if errorlevel 1 pause
