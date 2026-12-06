#!/bin/sh
# Mezzanine sender (one per path: mezz-a, mezz-b).
# Receives the engine's mezzanine MPEG-TS over UDP, adds a SCTE-35 PID to the PMT,
# injects splice_insert commands that the engine sends as XML (UDP 5001), and
# serves the result as an SRT listener on port 9000 (the receiver calls in:
# here the monitor, standing in for the MediaLive input; on AWS each path is a
# MediaConnect flow; dual SRT paths, ST 2022-7 optional).
# Note: MediaMTX is used only for live ingest; it re-muxes MPEG-TS and would
# drop the SCTE-35 PID, so the mezzanine paths do not go through it.
PATH_NAME="${PATH_NAME:-mezz-a}"
while true; do
  echo "mezz sender ${PATH_NAME}: udp:5000 -> SCTE-35 inject -> SRT listener :9000"
  tsp --realtime \
    -I ip 5000 --receive-timeout 10000 --buffer-size 8388608 \
    -P pmt --service 1 --add-pid 0x01F5/0x86 --add-registration 0x43554549 \
    -P spliceinject --service 1 --pid 0x01F5 --udp 5001 \
    -O srt --listener 9000 --multiple --transtype live --latency 500
  echo "mezz sender ${PATH_NAME}: restarting in 2 s"
  sleep 2
done
