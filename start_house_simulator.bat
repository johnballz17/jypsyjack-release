@echo off
title House Simulator - 1910 Whispering Pines Restoration
cd /d "%~dp0"
echo ========================================================
echo   HOUSE SIMULATOR: 1910 WHISPERING PINES RESTORATION
echo ========================================================
echo.
echo Starting local web server on port 8085...
echo Opening in default browser: http://localhost:8085/index.html
echo.
timeout /t 1 /nobreak >nul
start "" "http://localhost:8085/index.html"
python "%~dp0launcher.py" --server --port 8085
if %errorlevel% neq 0 (
    echo.
    echo Falling back to basic Python HTTP server...
    python -m http.server 8085
)
pause
