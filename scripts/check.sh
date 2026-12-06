#!/bin/sh
# Quick end-to-end check of a running demo. Prints PASS/FAIL per item.
B=${1:-http://localhost:8080}
pass=0; fail=0
ok()  { echo "PASS $1"; pass=$((pass+1)); }
bad() { echo "FAIL $1"; fail=$((fail+1)); }
j() { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }

S=$(curl -fs "$B/monitor/status") || { echo "FAIL monitor unreachable"; exit 1; }
[ "$(echo "$S" | j "d['engine'].get('encoder_alive')")" = "True" ] && ok "engine on air" || bad "engine on air"
[ "$(echo "$S" | j "all(h.get('ok') for h in d['hls'].values())")" = "True" ] && ok "HLS ladder fresh (720p, 360p)" || bad "HLS ladder"
[ "$(echo "$S" | j "d['dual_path_ok']")" = "True" ] && ok "both mezzanine SRT paths receiving" || bad "mezzanine paths"
[ "$(echo "$S" | j "any(p['pid']==0x1f5 for p in (d['mezzanine']['mezz-a'].get('analysis') or {}).get('pids',[]))")" = "True" ] \
  && ok "SCTE-35 PID present in mezzanine" || bad "SCTE-35 PID (wait 20 s after start)"
[ "$(echo "$S" | j "sum(1 for r in d['regions'].values() if r.get('role')=='leader')")" = "1" ] && ok "exactly one automation leader" || bad "automation leader"
curl -fs "$B/epg.xml" | grep -q "<programme" && ok "XMLTV EPG" || bad "EPG"
curl -fs "$B/api/asrun.csv" | grep -q ",start," && ok "as-run log" || bad "as-run log"
curl -fs "$B/ssai/720p/index.m3u8" | grep -q "#EXTINF" && ok "ad-stitched HLS manifest" || bad "SSAI manifest"
curl -fs "$B/cue/720p/index.m3u8" | grep -q "#EXTINF" && ok "SCTE-35-cued HLS manifest" || bad "cue manifest"
echo "$pass passed, $fail failed"
[ $fail -eq 0 ]
