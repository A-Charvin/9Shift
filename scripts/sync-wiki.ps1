# Mirror the in-app user guide (docs\guide) into the GitHub wiki.
#
#   scripts\sync-wiki.ps1           # clone/update the wiki, copy pages, show changes
#   scripts\sync-wiki.ps1 -Push     # ... and commit + push them
#
# The wiki is a separate git repository (9Shift.wiki.git). Requires write
# access to it (enable Wikis in the repo settings and authenticate as the
# repository owner). docs\guide stays the source of truth - this script only
# publishes a copy.
#
# Conventions applied while copying:
#   - README.md becomes the wiki Home page (Home.md).
#   - Links to other pages drop the .md ending (wiki pages are addressed
#     by name).
#   - Figure SVGs are copied to figures\ and their links prefixed.

param(
    [string]$WikiUrl = 'https://github.com/A-Charvin/9Shift.wiki.git',
    [string]$WorkDir = (Join-Path $env:TEMP '9shift-wiki'),
    [switch]$Push
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$guide = Join-Path $root 'docs\guide'
if (-not (Test-Path (Join-Path $guide 'README.md'))) {
    throw "No guide found at $guide"
}

if (Test-Path (Join-Path $WorkDir '.git')) {
    git -C $WorkDir pull --ff-only
} else {
    git clone $WikiUrl $WorkDir
}

$figures = Join-Path $WorkDir 'figures'
New-Item -ItemType Directory -Force -Path $figures | Out-Null

Get-ChildItem $guide -Filter *.md | ForEach-Object {
    $name = if ($_.Name -eq 'README.md') { 'Home.md' } else { $_.Name }
    $text = Get-Content $_.FullName -Raw
    # Wiki pages are addressed by name, without the .md ending.
    $text = $text -replace '\]\(([A-Za-z0-9_-]+)\.md\)', ']($1)'
    # Figures live in figures\ on the wiki.
    $text = $text -replace '\]\(([A-Za-z0-9_-]+\.svg)\)', '](figures/$1)'
    # Wiki-only extras (screenshots, notes) are appended here and never
    # reach the in-app guide.
    $extra = Join-Path $root "docs\wiki\extras\$($_.Name)"
    if (Test-Path $extra) {
        $text = $text.TrimEnd() + "`n`n" + (Get-Content $extra -Raw)
    }
    Set-Content -Path (Join-Path $WorkDir $name) -Value $text -Encoding utf8
}

Copy-Item (Join-Path $guide 'figures\*.svg') $figures -Force
$wikiFigures = Join-Path $root 'docs\wiki\figures'
if (Test-Path $wikiFigures) {
    Copy-Item (Join-Path $wikiFigures '*') $figures -Force
}

git -C $WorkDir add -A
if ($Push) {
    $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm'
    # The wiki repo has no configured identity; set one for this commit only.
    git -C $WorkDir -c user.name="Anand Charvin G." -c user.email="A-Charvin@users.noreply.github.com" commit -m "Sync user guide from the 9Shift repo ($stamp)"
    if ($LASTEXITCODE -ne 0) { throw 'Wiki commit failed.' }
    git -C $WorkDir push
    if ($LASTEXITCODE -ne 0) { throw 'Wiki push failed.' }
    Write-Host 'Wiki updated.'
} else {
    Write-Host 'Changes staged in the wiki clone (use -Push to publish):'
    git -C $WorkDir status --short
}
