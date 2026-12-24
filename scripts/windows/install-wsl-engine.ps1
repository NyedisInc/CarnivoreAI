<#
.SYNOPSIS
  Install or update the headless Carnivore engine inside WSL2 on Windows (issue #3598).
.DESCRIPTION
  Verifies WSL2 + systemd are active, provisions the Python 3.12 venv and .env/config.json
  inside the target WSL2 distro, installs carnivore-engine.service (KillMode=process,
  Restart=on-failure), and verifies http://127.0.0.1:8000/api/v1/health from Windows.
#>
[CmdletBinding()]
param(
  [string]$Distro = "",
  [string]$EngineDir = "~/carnivore-engine",
  [int]$Port = 8000
)

$ErrorActionPreference = "Stop"

$wslExe = Join-Path $env:SystemRoot "System32\wsl.exe"
if (-not (Test-Path $wslExe)) {
  throw "wsl.exe not found. Enable WSL2 first: wsl --install -d Ubuntu-24.04"
}

if (-not $Distro) {
  $raw = & $wslExe --list --quiet
  $distros = @($raw | ForEach-Object { ($_ -replace "`0", "").Trim() } | Where-Object { $_ -ne "" })
  if ($distros.Count -eq 0) {
    throw "No WSL2 distro found. Install one with: wsl --install -d Ubuntu-24.04"
  }
  $Distro = if ($distros -contains "Carnivore") { "Carnivore" } else { $distros[0] }
}

if ($Distro -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$') {
  throw "Invalid WSL distro name: $Distro"
}
if ($Port -lt 1 -or $Port -gt 65535) {
  throw "Invalid port: $Port"
}

Write-Host "[carnivore-win] target WSL2 distro: $Distro"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$wslRepo = (& $wslExe -d $Distro --exec wslpath -u $repoRoot).Trim()
if ($LASTEXITCODE -ne 0 -or -not $wslRepo) {
  throw "wslpath failed for $repoRoot"
}

$bashScript = @'
set -euo pipefail
ENGINE_RAW="$1"
WSL_REPO="$2"
PORT="$3"
case "$ENGINE_RAW" in
  "~/"*) ENGINE_DIR="$HOME/${ENGINE_RAW#\~/}" ;;
  "~")   ENGINE_DIR="$HOME" ;;
  *)     ENGINE_DIR="$ENGINE_RAW" ;;
esac
export PATH="$HOME/.local/bin:$PATH"
mkdir -p "$ENGINE_DIR" "$HOME/carnivore-projects" "$HOME/.local/state/Carnivore/logs"
rsync -a --delete --exclude '.git' --exclude 'venv' --exclude 'node_modules' --exclude '.env' --exclude 'config.json' "$WSL_REPO/" "$ENGINE_DIR/"
cd "$ENGINE_DIR"
if [ ! -x venv/bin/python3 ]; then
  if command -v uv >/dev/null 2>&1; then
    uv venv --python 3.12 venv
  else
    python3 -m venv venv
  fi
fi
if command -v uv >/dev/null 2>&1; then
  uv pip install --python venv/bin/python3 -r requirements.txt watchfiles==1.3.0 h2
else
  venv/bin/pip install -r requirements.txt watchfiles==1.3.0 h2
fi
[ -f config.json ] || cp config.example.json config.json
if [ ! -f .env ]; then
  umask 077
  CARNIVORE_INSTALL_PORT="$PORT" venv/bin/python3 -c '
import base64, os, secrets
port = os.environ["CARNIVORE_INSTALL_PORT"]
totp = base64.b32encode(os.urandom(20)).decode("ascii").rstrip("=")
jwt = secrets.token_urlsafe(48)
lines = [
    "HOST=0.0.0.0",
    f"PORT={port}",
    "CARNIVORE_DEV_RELOAD=false",
    "DEFAULT_WORKING_DIR=" + os.path.expanduser("~/carnivore-projects"),
    "LOG_DIRECTORY=" + os.path.expanduser("~/.local/state/Carnivore/logs"),
    "SESSION_TIMEOUT=3600",
    "LOG_LEVEL=INFO",
    f"TOTP_SECRET={totp}",
    f"JWT_SECRET={jwt}",
]
with open(".env", "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")
os.chmod(".env", 0o600)
'
fi
bash scripts/linux/install-engine-unit.sh --cwd "$ENGINE_DIR" --python "$ENGINE_DIR/venv/bin/python3"
'@

# Plugins run sandboxed under bubblewrap and refuse to start without it, so install it (root in WSL asks for no password).
& $wslExe -d $Distro -u root --exec bash -c 'command -v bwrap >/dev/null 2>&1 || { apt-get update -qq && apt-get install -y -qq bubblewrap; }'
if ($LASTEXITCODE -ne 0) {
  Write-Warning "could not install bubblewrap; plugins will not run until you run: wsl -d $Distro -u root apt-get install bubblewrap"
}

$bashScript = $bashScript -replace "`r`n", "`n"
$bashScript | & $wslExe -d $Distro --exec bash -s -- $EngineDir $wslRepo ([string]$Port)
if ($LASTEXITCODE -ne 0) {
  throw "WSL engine setup failed (exit $LASTEXITCODE)"
}

$healthUrl = "http://127.0.0.1:$Port/api/v1/health"
$ok = $false
for ($i = 0; $i -lt 30; $i++) {
  try {
    $resp = Invoke-WebRequest -UseBasicParsing -Uri $healthUrl -TimeoutSec 2
    if ($resp.StatusCode -eq 200) {
      Write-Host "[carnivore-win] engine healthy from Windows: $($resp.Content)"
      $ok = $true
      break
    }
  } catch {
    Start-Sleep -Seconds 1
  }
}

if (-not $ok) {
  throw "Carnivore engine did not answer at $healthUrl within 30s"
}
