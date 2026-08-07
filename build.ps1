$ErrorActionPreference = "Stop"
$projectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectDir

if (-not (Test-Path ".venv")) {
    python -m venv .venv
}

& ".\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check pyinstaller pystray pillow tzdata
$versionMatch = Select-String -Path "app.py" -Pattern '^APP_VERSION = "([^"]+)"$'
$version = $versionMatch.Matches[0].Groups[1].Value
$outputName = "StockDeskWidget-v$version"
& ".\.venv\Scripts\pyinstaller.exe" --noconfirm --clean --onefile --windowed --hidden-import "pystray._win32" --version-file "version_info.txt" --name $outputName "app.py"

Write-Host "Build complete: $projectDir\dist\$outputName.exe"
