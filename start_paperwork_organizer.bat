@echo off
title Paperwork Photo Auto-Organizer
cd /d "%~dp0"
python "paperwork_organizer\app.py"
if errorlevel 1 pause
