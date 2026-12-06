@echo off
setlocal
cd /d "%~dp0"

if exist "venv\Scripts\python.exe" (
    "venv\Scripts\python.exe" scripts\build_exe.py %*
) else (
    python scripts\build_exe.py %*
)

if %errorlevel% neq 0 (
    echo Packaging failed with error %errorlevel%.
    exit /b %errorlevel%
)

echo.
echo Packaging complete! Launch dist\BucketBridge\BucketBridge.exe
endlocal
