@echo off
REM Build a standalone Windows app. Run from the project root:  packaging\build.bat
python -m venv .venv || goto :err
call .venv\Scripts\activate.bat
python -m pip install -r requirements-dev.txt || goto :err
pyinstaller packaging\pzwd.spec --noconfirm || goto :err
echo.
echo Done. Run dist\PZWorkshopDownloader\PZWorkshopDownloader.exe
exit /b 0
:err
echo Build failed.
exit /b 1
