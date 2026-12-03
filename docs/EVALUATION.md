# Evaluation & evidence integrity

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

## What was deliberately *not* taken from that repo

- **X3D-M fight model.** Its weights are research/non-commercial only (RWF-2000), and it measured
  10.5 false alarms/hour on normal footage.
- **PAWS firearm detector.** Pipeline recall was 4% and it is AGPL.
- **ResNet50 appearance Re-ID.** It is weaker than our OSNet.

Relevant external evidence: that repo's port of our altercation heuristic scored **0 recall** on
UCF-Crime and on two Pune street fights. Our `running.py` scored 0 precision and 0 recall (n=6). Both stay
Beta. Score them with `score_events` on site footage before any demo claim.
