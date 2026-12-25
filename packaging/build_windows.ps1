$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[windows]"

python -m PyInstaller --noconfirm --clean --console --name AIRiversHub --paths src --add-data "src/airivers/web;airivers/web" packaging/hub_entry.py
python -m PyInstaller --noconfirm --clean --windowed --name AIRiversCompanion --paths src packaging/companion_entry.py
python -m PyInstaller --noconfirm --clean --console --name AIRiversAgent --paths src packaging/agent_entry.py
python -m PyInstaller --noconfirm --clean --console --name AIRiversRelay --paths src packaging/relay_entry.py

if (Get-Command ISCC.exe -ErrorAction SilentlyContinue) {
    & ISCC.exe packaging/AIRiversInstaller.iss
} else {
    Write-Warning "Inno Setup is not installed; installer script was not run."
}
