# Builds the release archives for testers from the last commit: dist\reats-video-studio-<version>.zip (Windows)
# and .tar.gz (Linux)
# Uncommitted changes are left out on purpose, and so is everything in .gitignore (.env, library, drafts, venv, ...),
# so unpacking the ZIP over an existing install never replaces a user's files. tests/ and tools/ are skipped
# (export-ignore in .gitattributes).
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$ver = (git -C $root show HEAD:VERSION).Trim()
if ($LASTEXITCODE -or -not $ver) { throw 'VERSION could not be read from the last commit' }
$dirty = git -C $root status --porcelain
if ($dirty) { Write-Warning 'Uncommitted changes are not part of the ZIP (it is built from the last commit).' }
$dist = Join-Path $root 'dist'
New-Item -ItemType Directory -Force $dist | Out-Null
$out = Join-Path $dist "reats-video-studio-$ver.zip"
git -C $root archive --format=zip --prefix=reats-video-studio/ -o $out HEAD
if ($LASTEXITCODE) { throw 'git archive failed' }
Write-Host "Release $ver -> $out"
# Linux: tar keeps the executable bit of install.sh for every unpacker (a ZIP keeps it only with Info-ZIP's unzip)
$tgz = Join-Path $dist "reats-video-studio-$ver.tar.gz"
git -C $root archive --format=tar.gz --prefix=reats-video-studio/ -o $tgz HEAD
if ($LASTEXITCODE) { throw 'git archive (tar.gz) failed' }
Write-Host "Release $ver -> $tgz"
