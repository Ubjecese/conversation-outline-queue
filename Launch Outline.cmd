@echo off
where /q pyw.exe
if errorlevel 1 (
    echo Python's windowed launcher, pyw.exe, was not found.
    echo See README.md for Windows setup.
    pause
    exit /b 1
)
start "" pyw.exe "%~dp0outline.py" %*
