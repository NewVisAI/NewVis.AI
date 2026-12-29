# Evaluation, evidence integrity & features ported from police-investigation-platform

Ported from the police-investigation-platform repo (2026-12). It adds three things that make our
claims checkable: a scorer for the Beta → Production gate, tamper evidence for the audit log and
alert evidence, and a grounding check on the AI summary.

## 1. Accuracy scorer: `evaluation/`

`evaluation/metrics.py` holds the pure scoring functions: precision, recall and F1 with 95% Wilson
intervals, temporal event matching, box matching, and Re-ID CMC/mAP. `evaluation/score_events.py` applies
them to our alerts and checks the [FEATURE_STATUS.md](../FEATURE_STATUS.md) promotion gate.

1. Label footage in a CSV like [`evaluation/labels_template.csv`](../evaluation/labels_template.csv).
   One row per incident. Normal footage gets one row with an empty `event_type` and its `duration_s`.
   **Use human labels only, never model output.**
2. Run the labelled videos through the offline reprocess (Upload tab). The alerts land in the DB with
   `video_path` and `frame_number`.
3. Score:
   ```powershell
   .\.venv-win\Scripts\python.exe -m evaluation.score_events --gt labels.csv --from-db --fps 25 --out report.json
   ```
   Alternatively, use `--pred pred.csv` (`video,event_type,start_s[,end_s]`).

A prediction counts as a hit if it overlaps a labelled interval (temporal IoU ≥ 0.1) or starts within 2 s of it.
**A repeated alert for the same incident counts as a false positive.** False alarms per camera-day
are measured on footage labelled as having no event of that type. Gate statuses:
- `insufficient_data` means fewer than 30 labelled events or under 2 h of normal footage.
- `fail` means a target was missed.
- `pass_pending_signoff` means the targets were met. A named person still has to sign off.

`--from-db` assumes `frame_number` indexes the source video at `--fps`. Spot-check a few alerts
against the clip before trusting the timings.

## 2. Tamper evidence

| What | How | Check |
|---|---|---|
| Audit log | Each row stores `prev_hash` and `entry_hash` (SHA-256). Editing, deleting or inserting a row breaks the chain. | `GET /api/audit/verify` (principal/tech/developer) |
| Alert snapshots and recorded clips | SHA-256 stored on the alert (`snapshot_sha256`, `clip_sha256`) when the file is written | `GET /api/alerts/{id}/verify` → `verified` / `altered` / `missing` / `not_fingerprinted` |

Limits:
- Someone with raw DB write access can rewrite the whole chain consistently. To catch that,
  anchor `head_hash` outside the DB (for example in the daily report).
- The chain lock is per-process, so it needs a single uvicorn worker (the current setup).
- Rows and files from before this change report as `legacy_unchained` or `not_fingerprinted`.
- Uploaded videos in an offline reprocess are not hashed. Only clips Sentinel records are.
- The ~2-minute `_full.mp4` clip is not fingerprinted yet, only the short clip in `video_path`.

## 3. AI summary grounding: `summary_grounding.py`

Before an LLM summary is shown, `summary_manager` checks it against the alerts it was given. The
text is rejected if it:
- states a time, GID or incident type (fight, weapon, fall, …) that no alert supports, or
- uses guilt or identity language.

A rejected summary is replaced by the deterministic rule-based summary, and the reason is logged.
These are pattern checks, not semantic proof.

## 4. Item-handling awareness: `item_handling.py` (Beta, off)

Enable it per site with `ITEM_HANDLING=1` or `"item_handling": true` in `deployment.json`. It raises an
`item_handling` alert, with a snapshot and clip, when a person's feet stay put for ≥ 8 s
(`ITEM_HANDLING_DWELL_S`) while the upper 60 % of their box keeps changing (median ≥ 0.03 and
≥ 1.5× the lower body). It fires once per stay, with a 60 s cooldown per track. The alert text says it is not
evidence of theft. Score it with `score_events` (event type `item_handling`) on the customer's
footage before quoting any number.

## 5. Backup & restore: `backup_restore.py`

```powershell
.\.venv-win\Scripts\python.exe backup_restore.py backup D:\Backups
.\.venv-win\Scripts\python.exe backup_restore.py verify D:\Backups\newvis-backup-<stamp>
.\.venv-win\Scripts\python.exe backup_restore.py restore D:\Backups\newvis-backup-<stamp> --yes   # server stopped
```

A backup holds a consistent DB copy, made with the SQLite online-backup API or `pg_dump`. It also holds
`alert_snapshots/`, `alert_clips/`, the site config files and `license.key`. `MANIFEST.json` records
SHA-256 for every file and the audit-chain head. Restore refuses a backup that fails verification, and
moves the current DB, folders and config aside to `*.pre-restore-<stamp>` first.

It does not include models, uploads, `reid_crops/`, `frames/` or `dev_keys/`. Alerts store absolute
paths, so restore into the same install folder. **Encrypt backups before they leave the site**:
they contain images of people.

## 6. Cited search answers: `search_citations.py`

`POST /api/query` now returns an `answer` object (`text`, `not_applied`), and each result has a
`cite_id` (`A<alert id>` or `E<n>`). The answer is a deterministic count of the returned records, citing
them. `not_applied` lists the parts of the question the parser did *not* turn into a filter, so the UI
warns instead of implying they were applied. Today those are time of day on alert searches, and colour
everywhere. The search page shows the answer line and a warning toast.

## What was deliberately *not* taken from that repo

- **X3D-M fight model.** Its weights are research/non-commercial only (RWF-2000), and it measured
  10.5 false alarms/hour on normal footage.
- **PAWS firearm detector.** Pipeline recall was 4% and it is AGPL.
- **ResNet50 appearance Re-ID.** It is weaker than our OSNet.

Relevant external evidence: that repo's port of our altercation heuristic scored **0 recall** on
UCF-Crime and on two Pune street fights. Our `running.py` scored 0 precision and 0 recall (n=6). Both stay
Beta. Score them with `score_events` on site footage before any demo claim.

## 6. Fall detector v2: `FALL_DETECTOR=v2` (off by default)

v1 (the default) fires when the box's **centroid** drops more than 0.5× the standing height within the
last **8 samples**. Neither condition holds for an ordinary fall:
- A person who falls in place keeps their feet on the floor line, so the centroid drops at most
  (H − h_lying)/2, which is always under H/2. Only falls toward the camera, which move down in the image, can satisfy v1.
- At a 30 Hz call rate, 8 samples is 0.27 s, shorter than a fall.

On synthetic boxes (3 directions × 5/10/15/30 Hz × 0.4/0.8/1.2 s falls), v1 detects 6 of 36 falls and v2 detects 33 of 36.
Neither fired on sitting, crouching, lying down slowly (4 s) or walking.
v2 uses a **1.5 s video-time window** and needs: was upright, now horizontal, box height ≤ 60 % of
standing height, and head (top edge) down ≥ 30 % of standing height. These are synthetic numbers only.
Score both modes on UR Fall and site footage with `score_events` before changing the default.

### UR Fall results (internal only, 2026-12-29)

UR Fall Detection is for **research and non-commercial use**. Use these numbers internally and do not publish them.
The dataset has 30 falls and 40 everyday-activity (ADL) clips, 6.6 min in all. The videos are 320×240 RGB (cam0, RGB half only) from a side-view camera about 1 m high.
The run used the full offline pipeline (yolov8n → ByteTrack → Re-ID → events) on CPU, with Re-ID on the histogram fallback because the container had no network for OSNet weights.

```
python -m evaluation.datasets.urfall download --dest data/urfall
python -m evaluation.datasets.urfall rgb      --dest data/urfall
python -m evaluation.datasets.urfall labels   --dest data/urfall
python -m evaluation.run_benchmark --videos data/urfall/rgb --gt data/urfall/labels.csv --fps 30 --out bench_out/urfall
```

v2 was tuned on the **dev** split (falls 1–15, ADL 1–20) and scored once on the **held-out test** split (falls 16–30, ADL 21–40).

| | dev falls | **test falls (held out)** | all 30 falls | ADL clips with a false alarm |
|---|---|---|---|---|
| v1 (default today) | 0/15 | **0/15** | 0/30 | 0/40 |
| v2 (before tuning) | 10/15 | 2/15 | 12/30 | 0/40 |
| v2 (tuned: GID-keyed history, EMA 0.5) | 14/15 | **4/15** (27 %, Wilson 95 % CI 11–52 %) | 18/30 | 0/40 |

Why the held-out split is low: in about 10 of its 11 misses the person falls (several from a chair) and ends up mostly
**below the frame's bottom edge**. YOLO no longer detects them even at conf 0.1, so no rule based on boxes can see the fall.
This is partly a property of the low camera, since a ceiling-mounted CCTV camera keeps the floor in view.
It is also a real failure mode: a fall behind a desk or out of view is missed. False alarms per camera-day can't be estimated
from 4 minutes of ADL footage, so treat "0/40 clips" as a sanity check, not a rate.

Two things this run found besides the scores:
- **v1 detects 0 of 30 real falls.** It should not stay the default once v2 passes review.
- ByteTrack drops the track at the moment of a fall and re-spawns a new ID. Re-ID keeps the GID, so v2 keys its fall history on (camera, GID).
