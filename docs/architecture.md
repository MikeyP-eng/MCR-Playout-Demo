# Architecture

```
                     +--------------------+      +--------------------+
  operator (Chrome)  |  automation-a (A)  |<---->|  automation-b (B)  |   dual-region control plane
        |            |  leader            | sync |  follower          |   (schedule, media, as-run,
        v            +---------+----------+      +----------+---------+    EPG, GUI, API)
   nginx :8080 ---------------/ playlists (pull) + as-run (push) \
        |                                   |
        |                         +---------v-----------+   live SRT/RTMP   +----------+
        |                         |  engine (STAND-IN)  |<------------------| mediamtx |<-- OBS / live-sim
        |                         |  local cache 24h+   |   (RTSP pull)     +----------+
        |                         |  graphics, switching|
        |                         +---+-----------+-----+
        |             mezzanine TS    |           |  HLS 720p + 360p, 2 s segments
        |             (UDP, CBR)      |           v
        |                  +----------+---+   hls volume ---> stitcher: /cue (SCTE-35 tags)
        |                  |              |                            /ssai (ad insertion)
        |             mezz-a          mezz-b   TSDuck: add SCTE-35 PID, inject splices,
        |              SRT :9000       SRT :9000   serve SRT (listener)
        |                  \              /
        +--- monitor  <-----+------------+   TSDuck probes: bitrate, CC errors, SCTE-35, PIDs
```

## Services

| Service | What it does | Code |
|---|---|---|
| automation-a / -b | Schedule (daily playlists, template fill, edits with on-air lock), media library with ingest and QC, as-run store and CSV, XMLTV EPG, operator GUI, control API via a playout adapter, region replication and failover. | `services/automation` |
| engine | **Stand-in** playout engine: pulls absolute-timed playlists from the leader region into a local cache, switches frame-accurately on the schedule clock with preloading, live take/return with join-in-progress, scheduled live windows, operator and scheduled ad breaks with SCTE-35, gap filler, progressive graphics, as-run with store-and-forward. One FFmpeg encoder produces the mezzanine and the HLS ladder. | `services/engine` |
| mezz-a / mezz-b | Two independent mezzanine paths. TSDuck adds the SCTE-35 PID (0x1F5) to the PMT, injects splice_insert commands from the engine, and serves the stream over SRT. | `services/mezz` |
| stitcher | Origin HLS with SCTE-35 manifest signalling (`/cue`), and server-side ad insertion (`/ssai`) that replaces break segments with targeted ads, with discontinuities. | `services/stitcher` |
| monitor | TSDuck probes on both SRT paths, HLS freshness, engine timing, region roles; alarms for the Status tab. | `services/monitor` |
| mediamtx | Live ingest gateway (SRT, RTMP, RTSP). | image `bluenviron/mediamtx` |
| live-sim | A simulated studio feed over SRT. | compose |
| mediagen | One-off job that generates the demo media library. | `services/mediagen` |
| nginx | Single front door on port 8080; region A first, B as backup. | `nginx/nginx.conf` |

## Key design choices

* **Control plane separate from media plane.** The engine only pulls playlists and
  pushes as-run. It keeps a cached playlist covering today and the next two days, so it
  airs for 24 h+ with both automation regions down (INF-RED-08/11, APP-AUT-33/34).
* **One leader, fenced by epoch.** A region becomes leader with a higher epoch than
  any it has seen. The player follows the highest-epoch leader; on restart the region
  holding the newest epoch leads, so no edits are lost. Followers forward operator
  writes to the leader.
* **Everything on a 2 s grid.** Items are slotted in whole GOPs and the engine's
  encoder starts on an even second, so every item and ad break starts on an IDR at a
  segment boundary. That makes SCTE-35 splice points, HLS segments and ad
  replacement frame-exact.
* **Progressive graphics, interlace at encode** (accepted change to INF-CHN-03). In
  interlaced mode the engine renders at twice the frame rate and the encoder
  interlaces top field first. `tests/field_order_test.py` proves the field order.
* **Dual mezzanine paths** (accepted change: dual SRT/MediaConnect default, 2022-7
  optional). Two independent senders, each with its own SCTE-35 injection and SRT
  output, each monitored separately.
* **CBR mezzanine** with null-packet stuffing (6.5 Mb/s here), which is what
  broadcast contribution expects and what lets TSDuck insert SCTE-35 without
  re-muxing.
* **GUI = API.** The GUI only uses the public HTTP API (`/docs` on each automation
  region shows the OpenAPI description).

## Known limits of the demo

* The engine is a stand-in: cut transitions only, one live input at a time, H.264 only.
* SCTE-35 in the mezzanine uses immediate splices (inserted when the break starts),
  so the cue can arrive slightly before the content switch after encoder delay. The
  real engine should signal splice times with PTS (pre-roll, APP-PLY-14).
* Ad insertion picks from two local creatives; there is no VAST ad server.
* Single channel, no users, roles, billing, licensing or tenancy.
* Both regions share one media volume (S3 cross-region replication on AWS).
