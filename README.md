# MCR Cloud Playout: local demo

A working, free, fully local demo of the MCR Cloud Playout system described in
the v0.6 spec. One command starts a complete channel on one computer: schedule,
playout, live switching, graphics, SCTE-35 ad breaks, dual-path mezzanine over SRT,
an HLS ladder, server-side ad insertion, EPG, as-run, monitoring and dual-region
automation.

> **The playout engine here is a stand-in** (Python + FFmpeg), not Brane's in-house
> engine. It exists so the rest of the system can be built and shown end to end.
> Everything around it (automation, scheduler, GUI, EPG, as-run, ad logic,
> monitoring) is the real code and is structured to move to AWS unchanged.

## Run it on Windows

Prerequisites: Windows 10 22H2 or 11, 8 GB RAM, about 15 GB disk, hardware
virtualization on (Task Manager > Performance > CPU > Virtualization: Enabled), and
[Docker Desktop](https://www.docker.com/products/docker-desktop/) installed with its
defaults (WSL 2) and showing "Engine running".

Then double-click **Start-Demo.bat**. It starts Docker Desktop if needed, builds and
starts everything (first run 5 to 15 minutes), waits for the channel to come on air
and opens http://localhost:8080. **Check-Demo.bat** prints PASS/FAIL for each part of
the chain, **Stop-Demo.bat** stops it, **Reset-Demo.bat** wipes the schedule and media.
**Share-Demo.bat** gives the running demo a free, password-protected public link
(Cloudflare quick tunnel behind an nginx password gate; `docker compose --profile share`),
and **Stop-Sharing.bat** turns it off.
[README-WINDOWS.txt](README-WINDOWS.txt) is the step-by-step guide with troubleshooting.

## Run it on the Chromebook

**1. Turn on Linux** (once): Settings > About ChromeOS > Developers > Linux development
environment > Set up. Give it at least 15 GB of disk. Open the **Terminal** app.

**2. Install Docker and the GitHub CLI** (once). Paste into the Terminal:

```sh
sudo apt-get update && sudo apt-get install -y ca-certificates curl git gh
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
```

Close the Terminal window and open it again (so the docker group applies).

**3. Get the code** (once). Sign in to GitHub and clone the private repo:

```sh
gh auth login        # choose GitHub.com, HTTPS, "Login with a web browser"
gh repo clone MikeyP-eng/MCR-Playout-Demo
```

(Alternative: on github.com, Code > Download ZIP, then in the Files app drag the
ZIP into "Linux files" and run `unzip MCR-Playout-Demo-main.zip`.)

**4. Start the demo:**

```sh
cd MCR-Playout-Demo
./scripts/start.sh
```

The first start builds the image and generates demo media (5 to 15 minutes).
Later starts take seconds. When it prints **On air**, open
**http://localhost:8080** in Chrome (if that doesn't load, use
**http://penguin.linux.test:8080**).

**5. Check it:** `./scripts/check.sh` prints PASS/FAIL for each part of the chain.

**Stop:** `docker compose down` (keeps schedule and media).
**Reset everything:** `docker compose down -v`.
**Update to the latest code:** `git pull && ./scripts/start.sh`.

## What to show (demo script)

| Step | Where | What happens |
|---|---|---|
| Channel on air | Playout tab | Program preview over WebRTC (well under a second behind air; HLS in the menu), on-air item with countdown, rest of today with NOW and NEXT highlighted. |
| Take Next / Hold | Playout tab | **Take Next** ends the on-air item at the next 2 s boundary and starts the next one; **Hold** keeps the on-air item (a finished clip freezes on its last frame) until Take Next. The rest of the day moves up or back by the same amount, so EPG and as-run stay true. Not available inside an ad break. |
| Rescue content | Playout tab, Library tab | Flag clips as rescue on the Library page (the station ident by default). Rescue airs automatically on a playlist hole, missing media, a stalled decoder or a lost live feed, and on demand with **Rescue now**. As-run logs each rescue with its reason; the Status tab alarms on automatic rescue. |
| Readiness | Playout tab | Next 3 hours checked every 5 s: media ingested and on disk, clip fits its slot, captions, secondary-event errors, live source online (MediaMTX); plus engine, rescue content and cache horizon. |
| Coming up | Playout tab | Poster and a playable preview of the next asset, with its video type, audio tracks and captions. |
| Daily grid | Schedule tab | Today's 24 h playlist (template-filled). Items on air or within 30 s are locked. Drag clips, an ad break or a live window from the library panel onto the playlist, drag rows to reorder (ad breaks move as one block), or use the insert, move and delete buttons. **Copy day to...** copies a day onto future days (today: only after the on-air item). Build tools: ad pod picker, live title/input/length, tick rows to copy, paste, repeat until a time or delete, fill to a time, hard starts, Undo, and a row edit panel (EPG title, pod editor, per-airing events). Warnings show missed hard starts and a day that does not end at midnight. |
| Media ingest | Library tab | Upload any video: it is normalised to the house format (720p25 H.264/AAC 48 kHz, every audio track kept) and QC'd (black and silence detection). Then schedule it. |
| Library details | Library tab | Click an item: poster, house and source video type, audio tracks (language and label editable), closed captions (embedded flag, SCC sidecars validated on upload), side files (attach, download, remove), rescue flag, QC notes. |
| Take live | Playout tab | "Take live" switches to the SRT studio feed (`live1`); "Return to schedule" joins the schedule in progress. Scheduled live windows switch automatically. |
| Graphics | Playout tab | Logo, clock and lower third on and off (rendered progressive; see the field-order test). |
| Ad breaks + SCTE-35 | Playout tab / Status | "Ad break now" (or any scheduled break) emits SCTE-35 splice_insert into both mezzanine paths; TSDuck on each path shows the event. |
| Break slate | Playout tab, "Break slate" | Any break time not filled by an ad (scheduled or "Ad break now") plays the break slate on the program and mezzanine path: a text slate ("We'll be right back" by default) or a looping house clip uploaded with kind `slate` (or a filler). The setting survives engine restarts. |
| Frame-exact ads | Library tab, Schedule tab | Uploads are conformed to an exact frame count at the house rate, with audio trimmed or padded to match, so an ad's on-air slot equals its source length. Ads in a break play back to back; the break as a whole starts and ends on the 2 s grid, and any remainder is break slate. Existing schedules are re-laid on start: today keeps each break's length (no on-air jumps), later days get tight breaks. |
| Secondary events | Secondary events tab, Playout tab | Events tied to a primary asset (clip or live window): SCTE-35 breaks (splice_insert or time_signal), logo on/off, lower third, countdown, full-screen card. Start and stop are each a reference point (asset start/end, marker, another event) plus a signed offset in frames, timecode or seconds. Calculated times preview as you type; the timeline shows markers, events and cue points; every airing runs them on the exact frame with lifecycle, late-event policy and priority. See [docs/secondary-events.md](docs/secondary-events.md). |
| Server-side ad insertion | Playout tab, player menu | "Viewer HLS with ad insertion" replaces the linear house ads with targeted ads during breaks (MediaTailor stand-in). "HLS + SCTE-35 cues" shows the cue-tagged origin. |
| Dual-region automation | `./scripts/failover-demo.sh` | Stop region A: B takes over in about 10 s. Stop B too: the player keeps airing from its local cache (covers more than 24 h). Restart: the region with the newest data leads. |
| EPG | EPG tab, `/epg.xml` | XMLTV generated from the schedule. |
| As-run | As-run tab, CSV | Every start, end, splice and gap with planned time and deviation. |
| Monitoring | Status tab | Alarms, both SRT paths (bitrate, continuity errors, SCTE-35, PID map), HLS freshness, engine timing, region roles. |

## Live input from OBS (optional)

The built-in `live-sim` service publishes a test studio feed so take-live works
without OBS. To use OBS on another computer instead: `docker compose stop live-sim`,
then in ChromeOS Settings > Linux > Port forwarding add UDP 8890. In OBS set
Stream > Custom, server `srt://<chromebook-ip>:8890?streamid=publish:live1`
(or RTMP `rtmp://<chromebook-ip>/live1` after forwarding TCP 1935).

## Tests

```sh
./scripts/check.sh                                              # end-to-end smoke check
docker compose run --rm engine python3 -m tests.field_order_test # interlace field-order test
docker compose exec automation-a python3 -m tests.test_gui_poc  # GUI POC: library, rescue, Take Next, Hold, copy day (edits playlists)
docker compose exec automation-a python3 -m tests.test_playlist_tools  # playlist build tools (rebuilds the day 5 days ahead)
./scripts/failover-demo.sh                                      # dual-region failover and cache
python3 scripts/soak.py 24                                      # 24 h unattended run, writes a CSV
```

The field-order test renders 50p progressive frames with graphics, interlaces and
encodes them exactly as the engine does for interlaced channels (1080i25, top field
first), then checks the signalled field order, the temporal order of the separated
fields and ffmpeg's `idet` result. Setting
`FIELD_TEST_CHAIN="tinterlace=mode=interleave_bottom,setfield=tff"` runs a negative
control that must FAIL.

## Settings

Copy `.env.example` to `.env` (start.sh does this). Useful: `X264_PRESET=ultrafast`
on slow machines, `VIDEO_SCAN=interlaced` to run the channel interlaced, `TZ` for the
schedule's day boundaries.

**WebRTC program preview from another computer:** the preview's media goes over port
8189 (UDP, TCP fallback). Opening the GUI on the same machine needs nothing. From
another computer, set `WEBRTC_HOST` in `.env` to this machine's LAN IP and restart
(`docker compose up -d`); on a Chromebook also forward port 8189 (UDP and TCP). If
WebRTC can't connect, the Program player falls back to HLS by itself after 8 s.

The stack uses well under one CPU core on a modern x86 machine (measured: about 0.8
core, 1 GB RAM). Images are multi-arch (amd64 and arm64); it has been tested on
x86-64 only so far.

## More

* [docs/architecture.md](docs/architecture.md): services, signal flow, design choices
* [docs/aws-mapping.md](docs/aws-mapping.md): what changes when this moves to AWS
* [docs/requirements-coverage.md](docs/requirements-coverage.md): which spec requirements the demo shows
