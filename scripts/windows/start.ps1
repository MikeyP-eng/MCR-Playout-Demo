# One-click start for the MCR playout demo on Windows (Docker Desktop).
# Run through Start-Demo.bat in the demo folder.
$ErrorActionPreference = 'Stop'
$root = Resolve-Path (Join-Path $PSScriptRoot '..\..')
Set-Location $root
$url = 'http://localhost:8080'

function Fail($msg) {
    Write-Host ''
    Write-Host $msg -ForegroundColor Red
    exit 1
}

function Test-Docker {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    docker info *> $null
    $ok = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = $old
    return $ok
}

Write-Host '== MCR Cloud Playout: local demo ==' -ForegroundColor Cyan

# 1. Docker Desktop installed?
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Host 'Docker Desktop is not installed. Opening the download page...' -ForegroundColor Yellow
    Start-Process 'https://www.docker.com/products/docker-desktop/'
    Fail 'Install Docker Desktop (default options), restart Windows, open Docker Desktop once, then run Start-Demo again. See README-WINDOWS.txt.'
}

# 2. Docker running? If not, start Docker Desktop and wait up to 3 minutes.
if (-not (Test-Docker)) {
    $dd = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
    if (Test-Path $dd) {
        Write-Host 'Starting Docker Desktop (can take a minute or two)' -NoNewline
        Start-Process $dd
        for ($i = 0; $i -lt 36 -and -not (Test-Docker); $i++) { Write-Host '.' -NoNewline; Start-Sleep 5 }
        Write-Host ''
    }
    if (-not (Test-Docker)) {
        Fail ("Docker is not running. Open Docker Desktop, wait until it says 'Engine running', then run Start-Demo again.`n" +
              "If Docker Desktop reports that virtualization is not enabled, turn on virtualization (Intel VT-x / AMD-V or SVM) in the PC's BIOS/UEFI. See README-WINDOWS.txt.")
    }
}

# 3. Settings file
if (-not (Test-Path '.env')) { Copy-Item '.env.example' '.env' }

# 4. Build and start
Write-Host 'Building and starting the demo. First run: about 5-15 minutes (downloads, image build, demo media). Later starts take seconds.' -ForegroundColor Cyan
$old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
docker compose up -d --build
$code = $LASTEXITCODE
# rebuilt services get new addresses: restart the front door so it finds them at once
if ($code -eq 0) { docker compose restart nginx | Out-Null }
$ErrorActionPreference = $old
if ($code -ne 0) {
    Fail ("Docker could not start the demo (see the messages above).`n" +
          "If a port is already in use, close the program using it (the demo needs ports 8080, 1935, 8554, 8890, 8189).`n" +
          "If a download failed, check the internet connection and run Start-Demo again.")
}

# 5. Wait for the channel to come on air (HLS playlist served by nginx)
Write-Host 'Waiting for the channel to come on air' -NoNewline
for ($i = 0; $i -lt 120; $i++) {
    try {
        $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 "$url/hls/720p/index.m3u8"
        if ($r.StatusCode -eq 200) {
            Write-Host ''
            Write-Host "On air. Opening $url" -ForegroundColor Green
            Start-Process $url
            Write-Host 'You can close this window; the demo keeps running in Docker until you run Stop-Demo.'
            exit 0
        }
    } catch { }
    Write-Host '.' -NoNewline
    Start-Sleep 5
}
Fail "Not on air after 10 minutes. Run Check-Demo, or in this folder run:  docker compose ps   and   docker compose logs engine"
