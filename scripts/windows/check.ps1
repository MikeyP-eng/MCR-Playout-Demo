# End-to-end check of a running demo on Windows. Prints PASS/FAIL per item.
param([string]$Base = 'http://localhost:8080')
$pass = 0; $fail = 0
function Ok($m)  { Write-Host "PASS $m" -ForegroundColor Green; $script:pass++ }
function Bad($m) { Write-Host "FAIL $m" -ForegroundColor Red;   $script:fail++ }
function Get-Text($path) {
    try { return (Invoke-WebRequest -UseBasicParsing -TimeoutSec 10 "$Base$path").Content } catch { return '' }
}

try { $s = Invoke-RestMethod -TimeoutSec 10 "$Base/monitor/status" }
catch { Write-Host 'FAIL monitor unreachable (is the demo running? run Start-Demo)' -ForegroundColor Red; exit 1 }

if ($s.engine.encoder_alive) { Ok 'engine on air' } else { Bad 'engine on air' }
$hlsOk = $true
foreach ($p in $s.hls.PSObject.Properties) { if (-not $p.Value.ok) { $hlsOk = $false } }
if ($hlsOk) { Ok 'HLS ladder fresh (720p, 360p)' } else { Bad 'HLS ladder' }
if ($s.dual_path_ok) { Ok 'both mezzanine SRT paths receiving' } else { Bad 'mezzanine paths' }
$pids = @()
if ($s.mezzanine.'mezz-a'.analysis) { $pids = @($s.mezzanine.'mezz-a'.analysis.pids | ForEach-Object { $_.pid }) }
if ($pids -contains 0x1f5) { Ok 'SCTE-35 PID present in mezzanine' } else { Bad 'SCTE-35 PID (wait 20 s after start)' }
$leaders = @($s.regions.PSObject.Properties | Where-Object { $_.Value.role -eq 'leader' }).Count
if ($leaders -eq 1) { Ok 'exactly one automation leader' } else { Bad 'automation leader' }
if ((Get-Text '/epg.xml') -match '<programme') { Ok 'XMLTV EPG' } else { Bad 'EPG' }
if ((Get-Text '/api/asrun.csv') -match ',start,') { Ok 'as-run log' } else { Bad 'as-run log' }
if ((Get-Text '/ssai/720p/index.m3u8') -match '#EXTINF') { Ok 'ad-stitched HLS manifest' } else { Bad 'SSAI manifest' }
if ((Get-Text '/cue/720p/index.m3u8') -match '#EXTINF') { Ok 'SCTE-35-cued HLS manifest' } else { Bad 'cue manifest' }
Write-Host "$pass passed, $fail failed"
if ($fail -gt 0) { exit 1 }
