# Secondary events: Brane's PRD cross-check and demo status

Source: Brane's draft PRD "Secondary Event Scheduling & Orchestration Engine" (v1.0 draft, email of Dec 6, 2026).
Cross-checked against spec v0.6 (`BraneKukulj/mcr-cloud-playout-specs`) and this demo.

Status key: **Done** = built and tested in the local demo. **Partial** = built, with the part noted still open.
**MVP** = proposed for the AWS MVP.

## Where it lives

| Part | File |
|---|---|
| Scheduling core (PRD component 1): model, reference points, signed offsets, frames and timecode, validation, wall-clock expansion | `services/automation/events.py` |
| API: events, calculated preview, markers, change log, upcoming occurrences | `services/automation/app.py` (`/api/events*`, `/api/markers/*`, `/api/audit`) |
| Orchestration (PRD component 2): lifecycle, late policy, priority and pre-emption, logging | `services/engine/secondary.py` |
| Execution adapters (PRD component 3): SCTE-35 (splice_insert / time_signal + segmentation_descriptor, out and in), logo, lower third, countdown, full-screen, with fades and z-order | `services/engine/engine.py`, `services/engine/graphics.py`, `services/common/scte35.py` |
| GUI: Secondary events tab (editor, calculated preview, timeline, markers, change log); live status on the Playout tab | `services/automation/web/` |
| Acceptance tests (pure): `python3 -m tests.test_events` | `tests/test_events.py` |

## Requirement cross-check

| PRD | Requirement | Spec v0.6 today | Demo |
|---|---|---|---|
| FR-001 | Event belongs to a primary asset (file, live, other) | APP-AUT-10 lists secondary events, no model | Done: library clips and live windows (`live:<path>`) |
| FR-002 | Independent start and stop | Gap | Done |
| FR-003 | Reference points: asset start/end, marker, other event start/end; extensible | APP-GFX-14 [C] partial (program start/end, segment, around ads) | Done; new types plug into the resolver |
| FR-004 | Signed offsets in h/m/s/frames, frame rates and timebases | APP-GFX-14 "with offsets" | Done: `+HH:MM:SS:FF`, `MM:SS`, `12f`, `4.5s`, drop-frame `;` at 29.97/59.94 |
| FR-005 | Calculate, validate, display start/stop/duration | Gap | Done |
| FR-006 | Common event model; type parameters stored apart | Gap | Done (`params` holds type-specific fields) |
| FR-007 | Many events per asset, overlap with rules | Gap | Done |
| FR-008 | Lifecycle Draft..Missed with timestamps | Gap | Done: all nine states, each transition in the as-run log |
| FR-009 | Create/edit/enable/disable/delete; recalc; audit | APP-AUT-46 (audit) | Done; operator permissions are APP-USR-* (MVP) |
| FR-010 | SCTE-35 splice_insert, time_signal, segmentation descriptors, out/in, duration, ids | APP-ADS-02/04, APP-ADS-08 | Done: both commands; one segmentation_descriptor per time_signal, no UPID yet (MVP: TID/ADI UPIDs per APP-ADS-08) |
| FR-011 | Ad breaks defined through the common event interface | APP-ADS-02 | Done (signal-only break; see open point 1) |
| FR-012 | Advance notification; cue time vs execution time | APP-PLY-14 (4 s default) | Partial: lead time sends the cue to the HLS manifests and ad stitcher ahead of the splice, logged separately from the splice. The mezzanine TS splice is sent at the splice point; a PTS-timed pre-roll in the TS needs the engine's PTS clock (APP-PLY-17), so MVP |
| FR-013 | SCTE-35 to downstream; signalling is not insertion | APP-ADS-* | Done: both mezzanine paths, HLS cue tags, ad stitcher |
| FR-014 | Graphic event types | APP-GFX-03, APP-GFX-14 | Done: lower third, full-screen, logo on/off, countdown. Sponsor/promo/emergency are templates on the HTML5 renderer (MVP) |
| FR-015 | Template, activate/deactivate, layer, z-order, priority, fades, animation | APP-GFX-03..16 | Partial: all except animation parameters (HTML5 renderer, MVP) |
| FR-016 | Asset moved: events follow | Gap | Done (events are expanded per airing) |
| FR-017 | Asset duration change: asset-end refs follow | Gap | Done |
| FR-018 | Asset replaced: recalc; invalid refs flagged | Gap | Partial: recalculation and flags done; a "replace item" action in the schedule GUI is MVP |
| FR-019 | User markers, addressable, validated | APP-ING-12 (auto cue points) | Done (manual markers; auto cue points from APP-ING-12 later) |
| FR-020 | Frame accuracy | APP-PLY-01 | Done: integer frame arithmetic; events fire on the exact frame |
| FR-021 | Media timeline authoritative; PTS continuity | APP-PLY-17 | Partial: media timeline mapped to the channel clock; TS PTS handling is the engine's (MVP) |
| FR-022 | PTP/NTP clock sync | APP-PLY-17 | Demo uses host NTP; PTP is MVP |
| FR-023 | Late events: execute, skip, cancel, flag | Gap | Done (flag raises a monitoring alarm) |
| FR-024 | Overlaps, priority, resource conflicts | Gap | Done: per-resource priority, pre-emption, warnings at edit time |
| FR-025 | Cancellation before and during execution | Gap | Done: a running break ends with SCTE-35 IN, graphics are taken off |
| FR-026 | Failed/missed detection, exposed to monitoring | APP-MON-* | Done (status API, Playout panel, monitor alarms) |
| FR-027 | Execution log and audit | APP-RPT-01, APP-AUT-46 | Done (as-run + change log) |
| FR-028 | One configuration screen for all types | APP-GUI-14 | Done |
| FR-029 | Timeline: asset, markers, events, overlaps, SCTE-35 cues | Gap | Done (basic) |
| FR-030 | Calculated preview before save | Gap | Done (live as you type) |
| FR-031 | Validation: missing ref, bad marker, bad offset, stop before start, outside asset, conflicts | Gap | Done (all six) |
| NFR-001..006 | Scale, extensibility, recovery, observability, determinism, timebase | Partial in v0.6 | Done for the demo: ~3,400 occurrences over 3 days with no late frames; events replicate to region B and ride in the player's playlist cache |

Acceptance criteria: AC-001..005 and AC-007..009 pass in `tests/test_events.py`; AC-006 (SCTE-35 OUT/IN at
15:00/16:00-style boundaries) and AC-010 (failure recorded and shown) pass end to end in the demo.

## Proposed for the spec (v0.7)

Add the PRD as a new section `APP-SEV-01..31` (FR-001..031) plus NFR and AC as test cases `TC-APP-SEV-*`, and
replace the one-line APP-AUT-10 with a pointer to it. APP-GFX-14 and APP-PLY-14 then reference APP-SEV.

## Open points (proposals sent to Brane)

1. **Mid-program break behaviour.** Event parameter `mode`: `signal_only` (default, built: program continues, downstream SSAI fills) or `pause` (MVP: the playlist splits the program at the event start, plays the pod or slate, then resumes; the schedule stretches by the break length).
2. **Live primaries have no asset end.** Built: asset end = end of the scheduled live window; markers are not offered on live. MVP: if the operator ends live early or it overruns, asset-end events re-anchor to the actual end, and inbound cues (SCTE-104, APP-PLY-13) become a reference type.
3. **Two kinds of break.** Keep both: playlist ad pods (primary events that play our ads, frame-exact, break slate) and signal-only breaks (secondary events). Both use the same SCTE-35 adapter; in the MVP the pod's cue is also generated by the event engine, so there is one code path.
4. **Scope.** PRD phase 1 and most of phase 2 are in the POC now. Phase 3 and the partial items above move to the MVP. The GUI POC items agreed earlier (about 4 to 5 days) are unchanged.
