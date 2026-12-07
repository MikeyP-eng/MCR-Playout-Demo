# GUI POC (Library / Schedule / Playout)

What was built for the POC rows of the GUI table Brane approved on Dec 7, and how each
item is built so the MVP extends it rather than replacing it.

| Item | Where | How it works | MVP / later |
|---|---|---|---|
| Library details: video type | Library tab, detail panel | ffprobe on ingest records the source's video type (codec, size, rate, scan, container) and the house-format copy's. Older items are filled in on start. | Technical metadata from MXF/IMF (AS-11, timecode track) |
| Library details: audio tracks | Library tab | Ingest keeps every audio track (track 1 airs). Language and label are editable and audited. | Track-to-output mapping per channel, loudness per track |
| Closed captions, SCC sidecar | Library tab | Embedded CEA-608/708 detected in the source. SCC sidecars are validated on upload (header, timecode order, hex words) and shown with caption count and first and last timecode. | Caption insertion on air (608/708 in the output), pass-through of embedded captions |
| Side files | Library tab | Any file attached per item (captions, artwork, documents), with download and remove; names sanitised; stored next to the media. | S3 with versioning at deployment |
| Rescue flag | Library tab (table and detail) | Flag one or more clips as rescue content; the station ident is flagged by default. | Per-channel rescue playlists |
| Rescue content | Playout tab, engine | The engine keeps the rescue decoder open and primed and switches on the next frame for: a playlist hole, missing media, a decoder stalled for 1 s, a live feed with no frames for 3 s, or **Rescue now**. As-run logs `rescue_start` / `rescue_end` with the reason; the Status tab alarms on automatic rescue and on no rescue content. | On AWS: MediaLive input failover to the rescue input, plus the engine's own rescue |
| Rest-of-day playlist, now/next | Playout tab | Rest of today with NOW and NEXT highlighted, start times, time to air, and a readiness dot per item. | |
| Take Next | Playout tab | Ends the on-air item at the next 2 s boundary (at least 2 s ahead) and starts the next one. The automation trims that item's slot, so the rest of the day moves up by the same amount and EPG and as-run stay true; the engine pulls the new playlist at once. Refused inside an ad break (it would cut the break short of its SCTE-35 duration). During a Take Live it returns to the schedule. | Permissions (operator role) |
| Hold | Playout tab | Keeps the on-air item on air past its end (a finished clip freezes on its last frame). Take Next then extends the held item to the next boundary and the day moves back by the same amount. Release hold returns to the schedule as planned. | Hold with a live source, hold timeout alarm |
| Take Live | Playout tab | Unchanged (take an SRT/RTMP path, return to schedule joins in progress). | |
| Readiness panel | Playout tab | `GET /api/readiness?hours=3`: per item, media ingested and on disk, clip fits its slot, captions, caption errors, secondary-event errors, live source online (MediaMTX API); channel checks for engine, rescue content, cache horizon and automation leader. | Ad decisioning and SSAI readiness, rights |
| Coming Up preview | Playout tab | Poster and a playable preview (range-served house file) of the next asset, with video type, audio tracks and captions. | |
| WebRTC program preview | Playout tab, Program player | Engine output goes over UDP to a small relay that re-encodes audio to Opus and publishes to MediaMTX; the GUI plays it over WHEP (well under a second behind air). Falls back to HLS by itself if WebRTC can't connect. | On AWS: MediaLive confidence output or MediaConnect to a WebRTC gateway |
| Drag-and-drop day builder | Schedule tab | Drag clips, an ad break or a live window from the library panel onto the playlist; drag rows to reorder. Ad breaks move as one block; on-air and locked items never move. | |
| Copy a day | Schedule tab, "Copy day to..." | Copies a day onto any future days with new item and break ids. Past days are refused; for today only the part after the on-air item is replaced. | Week templates |

All of it is HTTP API first (GUI = API): `PUT /api/media/{id}`, `POST /api/media/{id}/sidefile`,
`POST /api/control/take_next`, `/hold`, `/rescue`, `GET /api/readiness`,
`POST /api/days/{day}/reorder`, `/copy`. Operator actions go through the playout adapter,
so the MediaLive adapter maps them at deployment.

Tested end to end in the cloud with `tests/test_gui_poc.py` (42 checks, all pass), plus a
browser run: WebRTC preview playing, drag from the library and row drag in Chromium.

Not tested end to end: rescue on a playlist hole (it uses the same path as the tested
missing-media rescue; a hole only occurs at the end of a short day). Not built for the POC:
Excel export/upload and playlist versioning (MVP).
