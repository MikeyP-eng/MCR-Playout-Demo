# Share the running demo through a free Cloudflare quick tunnel, behind a password.
# Run through Share-Demo.bat. Stop sharing with Stop-Sharing.bat.
$ErrorActionPreference = 'Stop'
$root = Resolve-Path (Join-Path $PSScriptRoot '..\..')
Set-Location $root

function Fail($msg) { Write-Host ''; Write-Host $msg -ForegroundColor Red; exit 1 }

# The demo must be on air first.
try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 'http://localhost:8080/hls/720p/index.m3u8' | Out-Null }
catch { Fail 'The demo is not running. Run Start-Demo first, wait for "On air", then run Share-Demo.' }

# Password: keep the one in .env, or make a new one.
if (-not (Test-Path '.env')) { Copy-Item '.env.example' '.env' }
$lines = @(Get-Content '.env')
$pw = ''
foreach ($l in $lines) { if ($l -match '^SHARE_PASSWORD=(.*)$') { $pw = $Matches[1].Trim() } }
if (-not $pw) {
    $chars = 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789'.ToCharArray()
    $pw = -join (1..12 | ForEach-Object { $chars | Get-Random })
    $lines = @($lines | Where-Object { $_ -notmatch '^SHARE_PASSWORD=' }) + "SHARE_PASSWORD=$pw"
    Set-Content -Path '.env' -Value $lines -Encoding ASCII
}

Write-Host 'Starting the password gate and the public tunnel...' -ForegroundColor Cyan
$old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
docker compose --profile share up -d share-gate share-tunnel
$code = $LASTEXITCODE
$ErrorActionPreference = $old
if ($code -ne 0) { Fail 'Docker could not start sharing (see the messages above).' }

# The tunnel prints its https://<random>.trycloudflare.com address in its log.
Write-Host 'Waiting for the public address' -NoNewline
$link = ''
for ($i = 0; $i -lt 30 -and -not $link; $i++) {
    $ErrorActionPreference = 'Continue'
    $log = (docker compose logs --no-log-prefix share-tunnel 2>&1 | Out-String)
    $ErrorActionPreference = 'Stop'
    $found = [regex]::Matches($log, 'https://[a-z0-9-]+\.trycloudflare\.com')
    if ($found.Count -gt 0) { $link = $found[$found.Count - 1].Value } else { Write-Host '.' -NoNewline; Start-Sleep 3 }
}
Write-Host ''
if (-not $link) { Fail 'No public address after 90 seconds. Check the internet connection, then run Share-Demo again.  (docker compose logs share-tunnel)' }

$msg = "Link:      $link`r`nUser:      demo`r`nPassword:  $pw"
Set-Content -Path 'share-link.txt' -Value $msg -Encoding ASCII
try { Set-Clipboard -Value $msg } catch { }
Write-Host ''
Write-Host 'The demo is shared:' -ForegroundColor Green
Write-Host $msg
Write-Host ''
Write-Host 'Copied to the clipboard and saved in share-link.txt.'
Write-Host 'It works while this PC is on and Docker Desktop is running. The link changes if the PC or Docker restarts: run Share-Demo again for the new one.'
Write-Host 'Over the link the program preview uses HLS (a few seconds behind air) instead of WebRTC.'
Write-Host 'Stop sharing with Stop-Sharing.bat.'
