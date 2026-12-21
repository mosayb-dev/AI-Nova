$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$Installer = Join-Path $PSScriptRoot "scripts\install.ps1"
if (!(Test-Path $Installer)) { throw "Installer script was not found: $Installer" }
& $Installer
Write-Host "AI Nova setup completed. Start the backend with .\backend\run.ps1" -ForegroundColor Green
