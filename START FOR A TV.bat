@echo off
rem  The same, but other screens on the network (a TV, a phone) can open it too. By Ethan Brady & Ryan Raikes.
rem  Windows asks once whether to let it through: allow it on private networks.
call "%~dp0START.bat" --network %*
