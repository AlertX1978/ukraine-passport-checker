@echo off
setlocal
set "SOURCE_EXE=%~dp0UkrainePassportChecker.exe"
if not exist "%SOURCE_EXE%" (
    echo Place UkrainePassportChecker.exe next to install.bat.
    pause
    exit /b 1
)

powershell.exe -NoProfile -NonInteractive -Command ^
    "$ErrorActionPreference = 'Stop';" ^
    "$folder = Join-Path $env:USERPROFILE 'UkrainePassportChecker';" ^
    "$target = Join-Path $folder 'UkrainePassportChecker.exe';" ^
    "[IO.Directory]::CreateDirectory($folder) | Out-Null;" ^
    "if ($env:SOURCE_EXE -ne $target) { Copy-Item -LiteralPath $env:SOURCE_EXE -Destination $target -Force };" ^
    "$desktop = [Environment]::GetFolderPath('DesktopDirectory');" ^
    "$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $desktop 'Ukraine Passport Checker.lnk'));" ^
    "$shortcut.TargetPath = $target; $shortcut.WorkingDirectory = $folder; $shortcut.Save()"
if errorlevel 1 (
    echo Installation failed. Close the app and check the error above.
    pause
    exit /b 1
)
echo You can now open Ukraine Passport Checker from your desktop.
pause
