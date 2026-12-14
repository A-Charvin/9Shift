<#
.SYNOPSIS
    Run all 9Shift quality gates.
.DESCRIPTION
    Runs ruff, mypy, pytest (with junitxml), UI typecheck, lint, and build.
    Outputs pytest results to junitxml for CI parsing.
#>

$rootDir = Split-Path -Parent $PSScriptRoot
$uiDir   = "$rootDir\ui"
# A pinned local Bun is used when present; otherwise Bun from PATH.
$bunPath = if (Test-Path "$rootDir\tools\bun\bun.exe") { "$rootDir\tools\bun\bun.exe" } else { "bun" }

$failed = @()

# 1. Ruff
Write-Host "=== ruff check ==="
& $rootDir\.venv\Scripts\ruff.exe check $rootDir
if ($LASTEXITCODE -ne 0) { $failed += "ruff" }

# 2. mypy
Write-Host "`n=== mypy ==="
& $rootDir\.venv\Scripts\mypy.exe $rootDir\nineshift
if ($LASTEXITCODE -ne 0) { $failed += "mypy" }

# 3. pytest with junitxml
Write-Host "`n=== pytest (with junitxml) ==="
$pytestXml = "$env:TEMP\nineshift-pytest.xml"
& $rootDir\.venv\Scripts\pytest.exe --junitxml="$pytestXml" -q
if ($LASTEXITCODE -ne 0) { $failed += "pytest" }
Write-Host "JUnit XML written to: $pytestXml"

# 4. UI typecheck (bun run typecheck)
Write-Host "`n=== UI typecheck ==="
& $bunPath run --cwd $uiDir typecheck
if ($LASTEXITCODE -ne 0) { $failed += "UI typecheck" }

# 5. UI lint (oxlint via bun)
Write-Host "`n=== UI lint (oxlint) ==="
& $bunPath run --cwd $uiDir lint
if ($LASTEXITCODE -ne 0) { $failed += "UI lint" }

# 6. UI unit tests (bun test, run from the ui dir so discovery matches)
Write-Host "`n=== UI unit tests (bun test) ==="
Push-Location $uiDir
& $bunPath test
if ($LASTEXITCODE -ne 0) { $failed += "UI tests" }
Pop-Location

# 7. UI build (vite via bun)
Write-Host "`n=== UI build ==="
& $bunPath run --cwd $uiDir build
if ($LASTEXITCODE -ne 0) { $failed += "UI build" }

Write-Host "`n=== SUMMARY ==="
if ($failed.Count -eq 0) {
    Write-Host "ALL GATES PASSED" -ForegroundColor Green
    exit 0
} else {
    Write-Host "FAILED GATES: $($failed -join ', ')" -ForegroundColor Red
    exit 1
}