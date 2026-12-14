# Assemble the unzip-and-run 9Shift distribution (Windows).
#
#   scripts\build-dist.ps1          # build dist-app\
#   scripts\build-dist.ps1 -Zip     # ... and zip it
#
# Layout:
#   9Shift.bat                     launcher (sets env vars, starts the app)
#   app\nineshift\                 the Python package
#   app\docs\guide\                the in-app user guide (served by the API)
#   app\ui\dist\                   built static UI (FastAPI serves it)
#   python\                        Python runtime + site-packages
#   extensions\v<duckdb>\<plat>\    vendored DuckDB extensions (spatial, excel)
#
# Requirements before building: .venv installed and ui\dist built
# (tools\bun\bun.exe run --cwd ui build).

param(
    [string]$OutDir = (Join-Path $PSScriptRoot '..\dist-app'),
    [string[]]$Extensions = @('spatial', 'excel'),
    [string[]]$ExcludePackages = @(
        # Development-only packages - never shipped.
        'mypy', 'mypyc', 'pytest', '_pytest', 'pluggy', 'iniconfig',
        'pygments', 'httpx', 'httpcore', 'coverage', 'pytest_cov'
    ),
    [switch]$Zip
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$venv = Join-Path $root '.venv'
$uiDist = Join-Path $root 'ui\dist'
$venvPython = Join-Path $venv 'Scripts\python.exe'

if (-not (Test-Path $venvPython)) { throw "No .venv found - install the environment first." }
if (-not (Test-Path $uiDist)) {
    throw "ui\dist is missing - build the UI first (tools\bun\bun.exe run --cwd ui build)."
}

Write-Host "Cleaning $OutDir"
if (Test-Path $OutDir) { Remove-Item $OutDir -Recurse -Force }
$pythonOut = Join-Path $OutDir 'python'
$appOut = Join-Path $OutDir 'app'
New-Item -ItemType Directory -Force -Path $pythonOut, $appOut | Out-Null

# --- Python runtime -------------------------------------------------------
$homeLine = Get-Content (Join-Path $venv 'pyvenv.cfg') |
    Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -First 1
$basePython = ($homeLine -split '=', 2)[1].Trim()
Write-Host "Copying Python runtime from $basePython"
Copy-Item (Join-Path $basePython '*') $pythonOut -Recurse -Force
foreach ($trim in @(
    'include', 'libs', 'tcl',
    'Lib\test', 'Lib\idlelib', 'Lib\tkinter', 'Lib\turtledemo', 'Lib\ensurepip'
)) {
    $target = Join-Path $pythonOut $trim
    if (Test-Path $target) { Remove-Item $target -Recurse -Force }
}

# --- Site-packages (without dev tooling) ----------------------------------
$siteOut = Join-Path $pythonOut 'Lib\site-packages'
New-Item -ItemType Directory -Force -Path $siteOut | Out-Null
Copy-Item (Join-Path $venv 'Lib\site-packages\*') $siteOut -Recurse -Force
foreach ($name in $ExcludePackages) {
    Get-ChildItem $siteOut -Filter "$name*" -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
}
Get-ChildItem $siteOut -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

# --- The app: package, guide, built UI ------------------------------------
Write-Host "Copying the app"
Copy-Item (Join-Path $root 'nineshift') $appOut -Recurse -Force
$appPkg = Join-Path $appOut 'nineshift'
Get-ChildItem $appPkg -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
if (Test-Path (Join-Path $appPkg 'tests')) {
    Remove-Item (Join-Path $appPkg 'tests') -Recurse -Force
}
New-Item -ItemType Directory -Force -Path (Join-Path $appOut 'docs') | Out-Null
Copy-Item (Join-Path $root 'docs\guide') (Join-Path $appOut 'docs\guide') -Recurse -Force
Copy-Item $uiDist (Join-Path $appOut 'ui\dist') -Recurse -Force

# --- Vendored DuckDB extensions ------------------------------------------
$duckVersion = (& $venvPython -c "import duckdb; print(duckdb.__version__)").Trim()
$platform = 'windows_amd64'
$extOut = Join-Path $OutDir "extensions\v$duckVersion\$platform"
New-Item -ItemType Directory -Force -Path $extOut | Out-Null
$extSrc = Join-Path $env:USERPROFILE ".duckdb\extensions\v$duckVersion\$platform"
foreach ($ext in $Extensions) {
    $file = Join-Path $extSrc "$ext.duckdb_extension"
    if (-not (Test-Path $file)) {
        throw "Extension '$ext' not found at $file - install it once in the dev environment."
    }
    Copy-Item $file $extOut -Force
}
Write-Host "Vendored extensions: $($Extensions -join ', ') (DuckDB v$duckVersion)"

# --- Launcher -------------------------------------------------------------
$bat = @'
@echo off
setlocal
set "HERE=%~dp0"
set "PYTHONPATH=%HERE%app"
set "NINESHIFT_UI_DIR=%HERE%app\ui\dist"
set "NINESHIFT_DUCKDB_EXTENSION_DIR=%HERE%extensions"
"%HERE%python\python.exe" -m nineshift.launch
'@
Set-Content -Path (Join-Path $OutDir '9Shift.bat') -Value $bat -Encoding ASCII

$sizeMb = [math]::Round(
    (Get-ChildItem $OutDir -Recurse -File | Measure-Object Length -Sum).Sum / 1MB
)
Write-Host "Built $OutDir ($sizeMb MB unpacked)"

if ($Zip) {
    $zipPath = "$OutDir.zip"
    if (Test-Path $zipPath) { Remove-Item $zipPath -Force }
    Compress-Archive -Path "$OutDir\*" -DestinationPath $zipPath
    $zipMb = [math]::Round((Get-Item $zipPath).Length / 1MB)
    Write-Host "Zipped $zipPath ($zipMb MB)"
}
