@echo off
rem  Plasti-Dash, the P833 maintenance dashboard, to try out with a made-up floor. By Ethan Brady & Ryan Raikes.
rem  It brings its own Python: nothing gets installed on this PC.
title Plasti-Dash test: leave this window open
if not exist "%~dp0python\python.exe" goto unzip
"%~dp0python\python.exe" -I -B "%~dp0try\start.py" %*
echo.
pause
exit /b

:unzip
echo.
echo   Unzip it first: right-click the zip, choose "Extract All", open the new folder, and start it there.
echo.
pause
exit /b 1
