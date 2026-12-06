# MCR test pack

Fifteen test clips and a ~21-minute test schedule for the local demo, plus two
scripts: one loads them into a running channel, the other checks the run.
The full operator workflow is in the Google Doc "MCR Local Demo: Test Plan and Operator Workflow".

```sh
python3 scripts/load-test-schedule.py            # ingest clips + insert schedule after the item on air
python3 scripts/verify-test-run.py testpack/run-sheet-<time>.csv   # after the run
```

`load-test-schedule.py` options: `--at HH:MM` (insert at the first item boundary at
or after that channel time), `--repeat N`, `--upload-only`, `--base URL`.

## Clips (`clips/`)

| ID | File | Source format | Kind | Length | Tests |
|---|---|---|---|---|---|
| T01 | T01_bars_tone_1080i25.mxf | MXF OP1a, MPEG-2 1080i25 TFF, PCM 16-bit, 1 kHz -20 dBFS | filler | 20 s | line-up, interlaced MXF ingest |
| T02 | T02_countdown_10s_720p25.mp4 | H.264 720p25, AAC | filler | 10 s | start accuracy (beep + flash each second) |
| T03 | T03_programme_A_1080p2997.mov | QuickTime H.264 1080p29.97 | program | 120 s | 29.97 to 25 conversion, A/V sync pip |
| T04 | T04_programme_B_SD_4x3_576i.mpg | MPEG-PS, MPEG-2 720x576i 4:3, MP2 | program | 60 s | SD upscale, pillarbox |
| T05 | T05_programme_C_vertical_9x16.webm | WebM VP9 1080x1920 30p, Opus | program | 45 s | vertical source, pads |
| T06 | T06_programme_D_no_audio.mp4 | H.264 720p25, no audio | program | 30 s | silent track added, QC flags silence |
| T07 | T07_programme_E_5_1_audio.mp4 | H.264 1080p25, AAC 5.1 | program | 30 s | 5.1 to stereo downmix |
| T08 | T08_qc_trap_black_silence.mp4 | H.264 720p25, AAC | program | 40 s | QC flags black 15-18 s, silence 25-30 s |
| T09 | T09_ad_15s.mp4 | H.264 720p25 | ad | 15 s | break, SCTE-35 |
| T10 | T10_ad_30s.mp4 | H.264 720p25 | ad | 30 s | break, SCTE-35 |
| T11 | T11_ad_odd_14.92s.mp4 | H.264 720p25 | ad | 14.92 s | odd length, rounds to a 16 s slot |
| T12 | T12_ad_20s.mp4 | H.264 720p25 | ad | 20 s | break, SCTE-35 |
| T13 | T13_slate_be_right_back.mp4 | H.264 720p25 | filler | 10 s | slate after live |
| T14 | T14_not_a_video.mp4 | text file named .mp4 | program | - | ingest must FAIL; never airs |
| T15 | T15_long_form_10min.mp4 | H.264 720p25 | program | 600 s | long play, drift |

Every clip shows its ID, source format and purpose, a running timecode and a frame
counter. Programme clips flash a white square with a beep on each whole second
(lip-sync check). Regenerate with `python3 testpack/make_clips.py` (needs ffmpeg).

## Schedule (`test-schedule.json`)

Entries are `{"clip": ID}`, `{"break": [IDs]}` (one SCTE-35 cue-out for the whole
break) or `{"live": {"title", "path", "seconds"}}`, each with the test step it serves.
