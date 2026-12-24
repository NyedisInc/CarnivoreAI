<#
.SYNOPSIS
  Build the native Windows x64 Electron shell (unpacked dir + unsigned NSIS installer).
.DESCRIPTION
  Runs `npm ci` (or `npm install --no-audit --no-fund`) in macOS/ and packages the Windows
  x64 app into macOS/dist-win/ via electron-builder (docs/desktop-app.md Phase 4, issue #3598).
#>
[CmdletBinding()]
param(
  [switch]$DirOnly
)

$ErrorActionPreference = "Stop"

$macDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..\macOS")).Path
Push-Location $macDir
try {
  $nodeVer = (& node -v).Trim()
  Write-Host "[carnivore-win] node $nodeVer in $macDir"
  if (-not (Test-Path (Join-Path $macDir "node_modules\electron"))) {
    & npm install --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw "npm install failed ($LASTEXITCODE)" }
  }
  $target = if ($DirOnly) { "--dir" } else { "nsis" }
  $env:CARNIVORE_SKIP_PAYLOAD = "1"
  $env:CSC_IDENTITY_AUTO_DISCOVERY = "false"
  if ($DirOnly) {
    & npx electron-builder --win --x64 --dir --publish never --config.directories.output=dist-win
  } else {
    & npx electron-builder --win --x64 --publish never --config.directories.output=dist-win
  }
  if ($LASTEXITCODE -ne 0) { throw "electron-builder failed ($LASTEXITCODE)" }
  Write-Host "[carnivore-win] build output:"
  Get-ChildItem (Join-Path $macDir "dist-win") | Format-Table Name, Length -AutoSize
} finally {
  Pop-Location
}
