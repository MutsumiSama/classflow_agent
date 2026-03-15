Param(
    [string]$PythonExe = "python",
    [switch]$Clean
)

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot

if ($Clean) {
    if (Test-Path ".\build") { Remove-Item ".\build" -Recurse -Force }
    if (Test-Path ".\dist") { Remove-Item ".\dist" -Recurse -Force }
}

& $PythonExe -m PyInstaller .\classflow_agent.spec --noconfirm --clean

Copy-Item ".\config.yaml" ".\dist\classflow_agent\config.yaml" -Force
Copy-Item ".\README.md" ".\dist\classflow_agent\README.md" -Force
Copy-Item ".\USER_GUIDE.md" ".\dist\classflow_agent\USER_GUIDE.md" -Force

if (-not (Test-Path ".\dist\classflow_agent\data\raw")) {
    New-Item -ItemType Directory -Path ".\dist\classflow_agent\data\raw" -Force | Out-Null
}
if (-not (Test-Path ".\dist\classflow_agent\data\output")) {
    New-Item -ItemType Directory -Path ".\dist\classflow_agent\data\output" -Force | Out-Null
}
if (-not (Test-Path ".\dist\classflow_agent\data\history")) {
    New-Item -ItemType Directory -Path ".\dist\classflow_agent\data\history" -Force | Out-Null
}
if (-not (Test-Path ".\dist\classflow_agent\logs")) {
    New-Item -ItemType Directory -Path ".\dist\classflow_agent\logs" -Force | Out-Null
}

Write-Host ""
Write-Host "Build completed: .\dist\classflow_agent" -ForegroundColor Green
