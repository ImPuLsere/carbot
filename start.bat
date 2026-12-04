@echo off
cd /d "%~dp0"
set HF_HUB_DISABLE_SYMLINKS_WARNING=1
echo Carbot is running. Log: data\bot.log. Close this window to stop the bot.
:loop
rem log goes to a file so Claude can read it
".venv\Scripts\python.exe" -X utf8 main.py >> data\bot.log 2>&1
echo Bot stopped, restarting in 10 seconds... (close this window to turn it off)
timeout /t 10 >nul
goto loop
