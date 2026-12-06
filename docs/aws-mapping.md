# Moving to AWS

The demo is split so that the control plane moves as it is and only the media
plane is swapped for AWS Elemental services (as the spec requires).

| Demo piece | On AWS | Change needed |
|---|---|---|
| automation-a / -b (FastAPI, same code) | ECS/Fargate or EKS in two regions behind ALB/CloudFront | Replace `Store` (SQLite) with DynamoDB global tables or Aurora Global; replace HTTP leader probing with a DynamoDB lease (conditional writes). Media library on S3 with cross-region replication. |
| GUI | S3 + CloudFront (static) | None. |
| EPG, as-run | Same code; EPG published to S3/Gracenote | Exporters per destination (phase 2). |
| `PlayoutAdapter` | `MediaLiveAdapter` | Implement the stub in `services/automation/adapters.py`: input switch, SCTE-35 splice insert, motion graphics schedule actions. |
| engine (stand-in) | Brane's in-house engine on EKS/EC2 | The real engine meets the same contract: pull playlists and keep the local cache, push as-run, output mezzanine with SCTE-35. Engine to MediaLive handoff (compressed vs CDI) to be measured. |
| mezz-a / mezz-b (TSDuck + SRT) | MediaConnect flows (dual SRT; 2022-7 optional) | Configuration. |
| mediamtx (live ingest) | MediaConnect / MediaLive inputs (SRT, Zixi) | Configuration. |
| FFmpeg HLS ladder | MediaLive ABR encode + MediaPackage | Configuration; ladder per FAST destination profile. |
| stitcher | MediaTailor (with SpringServe as ad decision server) | Configuration; our `/cue` output corresponds to MediaPackage's SCTE-35 manifest conditioning. |
| monitor (TSDuck) | CloudWatch metrics/alarms from MediaConnect, MediaLive, MediaPackage plus independent probes | Keep a TSDuck probe as the independent check. |
| nginx | CloudFront + ALB | Configuration. |
