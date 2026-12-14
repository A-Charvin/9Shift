<#
.SYNOPSIS
    Start 9Shift dev servers (API + UI) in detached mode.
.DESCRIPTION
    Starts the FastAPI server (uvicorn) and Vite dev server in the background
    so they don't die at the 10-minute harness limit.
#>

$rootDir = "F:\ArcGISProjects\9Shift"
$uiDir   = "$rootDir\ui"

# Use uv from .venv if available, otherwise system
$uvPath = "$rootDir\.venv\Scripts\uv.exe"
if (-not (Test-Path $uvPath)) { $uvPath = "uv" }

Write-Host "Starting 9Shift API server (uvicorn)..."
Start-Process -FilePath $uvPath -ArgumentList "run uvicorn nineshift.api.main:app --reload" -WorkingDirectory $rootDir -WindowStyle Hidden -PassThru | Out-Null

Write-Host "Starting 9Shift UI server (Vite)..."
Start-Process -FilePath "npm" -ArgumentList "run dev" -WorkingDirectory $uiDir -WindowStyle Hidden -PassThru | Out-Null

Write-Host ""
Write-Host "Dev servers started in background:"
Write-Host "  API:  http://localhost:8000  (uvicorn nineshift.api.main:app --reload)"
Write-Host "  UI:   http://localhost:5173  (npm run dev)"
Write-Host ""
Write-Host "To stop them:"
Write-Host "  Stop-Process -Name python -ErrorAction SilentlyContinue"
Write-Host "  Stop-Process -Name node   -ErrorAction SilentlyContinue"