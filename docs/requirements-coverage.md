# Requirement coverage

Source: spec v0.6 (commit a03457c) as summarised in the review of 6 Dec 2026, plus
the changes Brane accepted on the one-pager. The spec repository itself is not
readable from this build yet (the Claude GitHub App is not installed on it), so this
table maps by requirement reference and area. When the spec's requirements JSON is
reachable, this becomes a generated per-requirement matrix.

Legend: **Shown** = working in the demo; **Partial** = mechanism shown, not the full
requirement; **Deployment** = needs AWS or partners; **Not in demo**.

## Key requirements

| Ref | Requirement (short) | Demo | How |
|---|---|---|---|
| INF-NET-01/02, APP-LIV-01 | Live inputs over SRT; outputs SRT, HLS, UDP/TS, RTMP | Shown (SRT and RTMP in, SRT and HLS out) | MediaMTX ingest; mezzanine SRT paths; HLS ladder. Zixi, DASH, RTP-FEC: deployment. |
| INF-NET-13 | Mezzanine TS, H.264/HEVC, 4:2:0 8-bit | Partial | H.264 CBR TS at 6.5 Mb/s (demo bitrate; spec 15-25 Mb/s is a setting). HEVC: deployment. |
| INF-NET-14 (changed) | Dual SRT / MediaConnect paths default, ST 2022-7 optional | Shown | mezz-a and mezz-b, each monitored. |
| INF-RED-08/11, APP-AUT-33/34 | 24 h playout from committed schedule and local cache with control plane down; one fenced authority | Shown | Player cache covers today + 2 days; epoch-fenced leader; `scripts/failover-demo.sh`. |
| Brane: automation always dual-region | Two automation regions even on Basic | Shown (simulated) | automation-a/-b with replication and automatic promotion. |
| INF-RED-05 | Switch to backup within 10 s | Shown for automation | Promotion after 10 s without the leader; output path redundancy is dual SRT. |
| INF-CHN-03 (changed) | Progressive graphics, interlace at encode, field-order test | Shown | `VIDEO_SCAN=interlaced`; `tests/field_order_test.py` (PASS, negative control FAILs). |
| APP-PLY-17/18 | Master clock, A/V within ±1 frame, IDR at every splice | Partial | Single schedule clock (NTP via host); A/V locked per frame; every item and break on an IDR at a 2 s boundary. TR 101 290 full check: deployment (TSDuck shows CC errors only). |
| APP-ADS-04 | SCTE-35 authoring, automatic and manual | Shown | Scheduled breaks and "Ad break now" emit splice_insert into both mezzanine paths and HLS manifests. |
| APP-ADS-24 | MediaTailor first, SpringServe | Deployment | Local stitcher demonstrates the SSAI flow. |
| APP-EPG-13 | EPG generated from the schedule | Shown | `/epg.xml` (XMLTV). Gracenote: phase 2. |
| APP-PLY-09 | Engine decision (in-house hybrid) | Not in demo | Engine is a clearly marked stand-in. |
| APP-NLS-01/02 | Nielsen watermarking in MediaLive | Deployment | |
| INF-BIL / LIC / PAY | Billing, licensing, payments | Not in demo | |

## Other requirements the review marked as demo-able

| Ref | Demo |
|---|---|
| APP-AUT-25 (scheduler UX), APP-AUT-26 (correct timing and DST) | Shown: daily grid with lock, drag-and-drop build from the library, insert/move/delete, copy a day onto future days; days built in the channel's time zone (`TZ`), so DST days are 23 h / 25 h. |
| APP-AUT-27 (breaks for SSAI and faults), APP-ADS-01, APP-LIV-10 (live ad control) | Shown: scheduled and manual breaks, also during live. |
| APP-AUT-30 (no dead air) | Shown: rescue content (flagged in the library) airs on a playlist hole, missing media, a stalled decoder or a lost live feed, and on demand (Rescue now); as-run logs each rescue with its reason. Without rescue content: filler, then slate. |
| APP-ING-09/12 (ingest paths, black/silence QC) | Shown: upload in GUI, normalisation to house format, black and silence detection. |
| APP-LIV-04/05/06/09 (live resilience, take live, emergency) | Partial: take live / return, scheduled live windows, slate and reconnect when the feed drops. |
| APP-GFX-14/16 (graphics automation) | Partial: logo, clock, lower third from the GUI/API, and scheduled as secondary events (lower third, full-screen, logo, countdown) with offsets from asset start/end, markers or other events; see docs/secondary-events.md. HTML5 renderer and Singular: deployment. |
| APP-MON-06/07 (MCR monitoring, dead-air prevention) | Partial: Status tab and alarms, Playout readiness panel (next 3 h), WebRTC program preview; no multiviewer. |
| Operator transport (Take Next, Hold) | Shown on the Playout tab; the schedule moves by the same amount so EPG and as-run stay true. See docs/gui-poc.md. |
| Library metadata (video type, audio tracks, captions, side files) | Shown: probed on ingest (source and house format), every audio track kept with editable language and label, SCC sidecars validated, side files attached per item. Caption insertion on air: MVP. |
| APP-RPT-01/03 (as-run CSV, ad reconciliation) | Shown: as-run with planned vs actual and splice events, CSV export. |
| APP-API-01..06 (GUI = API, OpenAPI) | Partial: everything the GUI does is an HTTP API; OpenAPI at `/docs` per region. No auth, keys or webhooks. |
| APP-PLY-14 (4 s pre-roll) | Not yet: splices are immediate (see architecture limits). |
| APP-RGT, APP-USR, INF-SEC, INF-TEN | Not in demo (single tenant, no users). |
