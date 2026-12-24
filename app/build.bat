@echo off
rem Builds BrowseMulti.exe and, if Inno Setup is installed, the installer.
cd /d "%~dp0"
echo === Building BrowseMulti ===
python -m venv buildenv || goto :error
call buildenv\Scripts\activate || goto :error
python -m pip install --upgrade pip pyinstaller psutil cryptography sv-ttk || goto :error
pyinstaller --noconfirm --clean --onefile --windowed --icon icon.ico --add-data "icon.png;." --name BrowseMulti main.py || goto :error
echo.
echo Program built: dist\BrowseMulti.exe
set "ISCC="
for %%P in ("%ProgramFiles(x86)%\Inno Setup 6" "%ProgramFiles%\Inno Setup 6" "%LOCALAPPDATA%\Programs\Inno Setup 6" "%ProgramFiles(x86)%\Inno Setup 7" "%ProgramFiles%\Inno Setup 7" "%LOCALAPPDATA%\Programs\Inno Setup 7") do (
  if exist "%%~P\ISCC.exe" if not defined ISCC set "ISCC=%%~P\ISCC.exe"
)
if not defined ISCC goto :noinstaller
"%ISCC%" installer.iss || goto :error
echo.
echo Installer built: installer_output\BrowseMulti-Setup.exe
goto :eof

:noinstaller
echo.
echo Inno Setup was not found, so the installer was skipped.
echo To make the installer: install Inno Setup from https://jrsoftware.org/isdl.php and run build.bat again.
goto :eof

:error
echo.
echo Something went wrong. Scroll up to read the error.
exit /b 1
