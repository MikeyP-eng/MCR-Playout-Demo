# GUI POC (Library / Schedule / Playout)

What was built for the POC rows of the GUI table Brane approved on Dec 7, and how each
item is built so the MVP extends it rather than replacing it.

| Item | Where | How it works | MVP / later |
|---|---|---|---|
| Library details: video type | Library tab, detail panel | ffprobe on ingest records the source's video type (codec, size, rate, scan, container) and the house-format copy's. Older items are filled in on start. | Technical metadata from MXF/IMF (AS-11, timecode track) |
| Library details: audio tracks | Library tab | Ingest keeps every audio track (track 1 airs). Language and label are editable and audited. | Track-to-output mapping per channel, loudness per track |
| Closed captions, SCC sidecar | Library tab | Embedded CEA-608/708 detected in the source. SCC sidecars are validated on upload (header, timecode order, hex words) and shown with caption count and first and last timecode. | Caption insertion on air (608/708 in the output), pass-through of embedded captions |
| Side files | Library tab | Any file attached per item (captions, artwork, documents), with download and remove; names sanitised; stored next to the media. | S3 with versioning at deployment |
| Use in automatic fill | Library tab (detail) | Untick for test clips and one-off items: fill to time, template days and regenerate then leave the clip out. Fill also skips a programme that does not fit the gap and takes the next one in rotation, instead of closing the gap with a long run of fillers. | |
| Rescue flag | Library tab (table and detail) | Flag one or more clips as rescue content; the station ident is flagged by default. | Per-channel rescue playlists |
| Rescue content | Playout tab, engine | The engine keeps the rescue decoder open and primed and switches on the next frame for: a playlist hole, missing media, a decoder stalled for 1 s, a live feed with no frames for 3 s, or **Rescue now**. As-run logs `rescue_start` / `rescue_end` with the reason; the Status tab alarms on automatic rescue and on no rescue content. | On AWS: MediaLive input failover to the rescue input, plus the engine's own rescue |
| Rest-of-day playlist, now/next | Playout tab | Rest of today with NOW and NEXT highlighted, start times, time to air, and a readiness dot per item. | |
| Take Next | Playout tab | Ends the on-air item at the next 2 s boundary (at least 2 s ahead) and starts the next one. The automation trims that item's slot, so the rest of the day moves up by the same amount and EPG and as-run stay true; the engine pulls the new playlist at once. Refused inside an ad break (it would cut the break short of its SCTE-35 duration). During a Take Live it returns to the schedule. | Permissions (operator role) |
| Hold | Playout tab | Keeps the on-air item on air past its end (a finished clip freezes on its last frame). Take Next then extends the held item to the next boundary and the day moves back by the same amount. Release hold returns to the schedule as planned. | Hold with a live source, hold timeout alarm |
| Take Live | Playout tab | Take an SRT/RTMP path; return to schedule joins in progress. A path MediaMTX shows with no signal is refused with a warning (taking it would put black on air); the operator can take it anyway. | |
| Readiness panel | Playout tab | `GET /api/readiness?hours=3`: per item, media ingested and on disk, clip fits its slot, captions, caption errors, secondary-event errors, live source online (MediaMTX API); channel checks for engine, rescue content, cache horizon, automation leader, and whether today and the next 7 days each end exactly at midnight (a re-ingested or deleted clip can push a day over without anyone opening it). | Ad decisioning and SSAI readiness, rights |
| Coming Up preview | Playout tab | Poster and a playable preview (range-served house file) of the next asset, with video type, audio tracks and captions. | |
| WebRTC program preview | Playout tab, Program player | Engine output goes over UDP to a small relay that re-encodes audio to Opus and publishes to MediaMTX; the GUI plays it over WHEP (well under a second behind air). Falls back to HLS by itself if WebRTC can't connect. | On AWS: MediaLive confidence output or MediaConnect to a WebRTC gateway |
| Drag-and-drop day builder | Schedule tab | Drag clips, an ad break or a live window from the library panel onto the playlist; drag rows to reorder. Ad breaks move as one block; on-air and locked items never move. | |
| Copy a day | Schedule tab, "Copy day to..." | Copies a day onto any future days with new item and break ids. Past days are refused; for today only the part after the on-air item is replaced. | Week templates |
| Ad pod picker and pod editor | Schedule tab, Ad break row; row edit panel | Build the pod from any ads in airing order before inserting; edit a scheduled break's ads (add, remove, reorder). The break is re-laid (exact ad lengths, slate tail to the 2 s grid, SCTE-35 duration) and keeps its cue id. | Ad decisioning |
| Live window settings | Schedule tab, Live row; row edit panel | Title, live input path and length (HH:MM:SS) on insert, and editable afterwards. | |
| Multi-select, copy/paste, delete | Schedule tab, Selection row | Tick rows (shift-click for a range). Copy and paste after the selected row on any day, N times (new ids and break ids); delete ticked rows with a confirm. | |
| Repeat until, fill to time | Schedule tab, To a time row | Repeat the ticked block until a clock time; fill after the selected row with programmes and fillers so the next row starts exactly at a time (last filler trimmed to the 2 s grid). | |
| Hard starts | Row edit panel; Fix hard starts | Pin a row to a clock time. Early or late shows on the row and in the day warnings; Fix hard starts fills before early rows and reports late ones. | |
| Undo | Schedule tab, Undo | Last 30 playlist changes per day. What is on air stays; the undone version applies from the first editable row. | |
| Day warnings | Schedule tab | Hard starts missed, and the day ending before or after midnight (anything past midnight is cut off). Refill from template now ends the day exactly at midnight. | |
| Per-airing events | Row edit panel | Lists every secondary event on that airing (clip, live input, live programme, airing-only) with a tick to skip one on this airing only; "Add event for this airing" opens the Events tab on `item:<id>`. | |
| Live programme events | Secondary events tab | Events can attach to every live window with a title (`livetitle:<title>`) as well as to every window on an input (`live:<path>`). A live preview uses the next scheduled window's real length. | |
| EPG titles | Row edit panel | EPG title per row (or for all ticked rows). Rows next to each other with the same EPG title are one EPG programme; `-` joins a row to the programme before it. The EPG covers a week. | |

All of it is HTTP API first (GUI = API): `PUT /api/media/{id}`, `POST /api/media/{id}/sidefile`,
`POST /api/control/take_next`, `/hold`, `/rescue`, `GET /api/readiness`,
`POST /api/days/{day}/reorder`, `/copy`, `/insert`, `/break`, `/update_item`, `/set_many`, `/paste`,
`/repeat`, `/fill`, `/fix_hard_starts`, `/delete_many`, `/undo`, `GET /api/days/{day}/item_events`,
`GET /api/event_assets`. Operator actions go through the playout adapter,
so the MediaLive adapter maps them at deployment.

Playlist build tools are tested with `tests/test_playlist_tools.py` (36 checks).

Tested end to end in the cloud with `tests/test_gui_poc.py` (42 checks, all pass), plus a
browser run: WebRTC preview playing, drag from the library and row drag in Chromium.

Not tested end to end: rescue on a playlist hole (it uses the same path as the tested
missing-media rescue; a hole only occurs at the end of a short day). Not built for the POC:
Excel export/upload and playlist versioning (MVP).
