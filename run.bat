@echo off
setlocal
cd /d "%~dp0"
set BATCH_HOST=127.0.0.1
set BATCH_PORT=8765
python -m app.main
endlocal
