# Production readiness report: Sentinel / NewVis.AI

**Date:** 2026-12-29, updated 2026-12-30 (round 2: detection, falls, Re-ID) · **Branch:** `claude/confident-pasteur-u29fv6` (PR #7) · **Test box:** 4-core CPU, no GPU, Linux, Python 3.13

## Verdict

**Not production-ready yet.**
- **Ready, after this branch:** security, the API and the deterministic zone, line and occupancy logic.
- **Not ready:** detection accuracy, fall detection, and capacity per box.
- **Not testable here:** cross-camera Re-ID, GPU capacity and long-run stability need hardware or files this box doesn't have.

| Area | Status | One-line reason |
|---|---|---|
| Security | **Ready after this branch** | 9 real vulnerabilities found and fixed, verified against a live server. The 3 remaining are process items (see §1). |
| API / features | **Ready after this branch** | All 70 routes probed. The 500s on fresh installs are fixed. Upload → process → playback works end to end. |
| Zones / lines / occupancy (sold as Production) | **Ready after this branch** | They had no tests. They now have tests, plus a fix for an alert storm. |
| Person detection + tracking | **Improved, not ready** | yolov8s at 960 px lifts held-out MOT17 recall from 35 % to 44 % (MOTA 32 → 38 %). It still misses over half the people in dense crowds, and it's a GPU setting, not a CPU one. |
| Fall detection | **Improved, not ready** | The shipped v1 rule detected 0 of 30 real falls. v3 (`FALL_DETECTOR=v3`) catches 20/30 with 0 false alarms in 40 activity clips, but only 5 of the 15 held-out falls. |
| Re-ID (within camera) | **Fixed: default changed** | Three matcher bugs fixed and `REID_MATCHER=v2` is now the default. Without the OSNet file, the old matcher **halved** identity accuracy (IDF1 37.7 → 18.3 %). |
| Cross-camera Re-ID | **Unmeasured** | No multi-camera dataset is reachable from here. The embedding itself is measured: OSNet rank-1 77 %, mAP 75 %. |
| Real-time capacity | **Not ready on CPU** | About 5 cameras per 4-core box. A 300-camera school needs the GPU numbers, which are still pending. |
| Reliability | **Partial** | No leak in 10 min, and a frame-dropping race is fixed. A 24–72 h soak hasn't been done. |

Unit tests: **144 pass** (14 modules before this work; 4 added: `test_auth`, `test_zones_lines`,
`test_live_batching`, plus new cases in `test_fall` and `test_reid`).

### What changed in round 2 (2026-12-30)
| Area | Round 1 | Round 2 |
|---|---|---|
| Detection, held-out MOT17 recall / MOTA | 35.3 % / 31.7 % (yolov8n 640, today) | **44.1 % / 38.2 %** (yolov8s 960 / conf 0.25, flag) |
| Falls, all 30 / held-out 15 / false alarms in 40 activity clips | v2: 18 / 4 / 0 | **v3: 20 / 5 / 0** |
| Re-ID embedding (MOT17 crops) | unmeasured | OSNet rank-1 **77 %**, mAP 75 %; colour fallback rank-1 45 % |
| Re-ID end to end, held-out IDF1 | unmeasured | tracker alone 37.7 %; fallback + old matcher **18.3 %**; fallback + new matcher 35.3 %; OSNet + new matcher 37.9 % |
| Default changed | none | **`REID_MATCHER=v2`** (the user approved it on 2026-12-30) |

---

## 1. Security

### Method
- **Static analysis:** bandit over the whole repo.
- **Dependencies:** pip-audit on `requirements-windows.txt`.
- **Secrets:** detect-secrets over the tracked files.
- **Manual review** of `backend/auth.py`, `backend/server.py`, `license_validator.py` and `docker-compose.yml`.
- **Black-box attack:** `security/api_attack_test.py` run against a live uvicorn on a scratch DB. It sends every route from `/openapi.json` without login and as the view-only principal role, and tries path traversal (7 variants), the login lockout, upload abuse, headers, CORS, rate limits and the WebSocket.

### Found and fixed (all verified on the live server after the fix)

| # | Severity | Finding | Fix |
|---|---|---|---|
| 1 | **Critical** | `/static` was a public mount. Uploaded and processed **CCTV footage** (`uploads/`, `outputs/`) could be downloaded without logging in. | Token-checked route with realpath containment. Auth runs before the existence check, so file names can't be probed. Only `marketing/` stays public. |
| 2 | **High** | **The brute-force lockout never fired.** Each failure reset the counter, so after 20 wrong passwords `attempts=1` and the right password still worked. | 15-min failure window. Verified: locked after 5 tries, over HTTP too. |
| 3 | **High** | Session tokens were stored in plaintext in the DB and its backups. | SHA-256 at rest. |
| 4 | **High** | Tokens passed as `?token=` were written in plain text to the uvicorn access log. | A log filter redacts them (92 of 92 redacted in the test run). |
| 5 | High | **150 known CVEs** across 14 pinned dependencies (Pillow alone: 68). | 12 packages bumped. **7 advisories remain** (orjson ×6, Pillow ×1), which have no fixed release yet. |
| 6 | Medium | `docker-compose.yml` hard-coded the Postgres and admin passwords and published Postgres on `0.0.0.0:5432`. | Secrets come from `.env` (`.env.example` added) and the port is unpublished. |
| 7 | Medium | The built-in default passwords (`dev@sentinel` …) were accepted in any deployment. | `SENTINEL_PRODUCTION=1` refuses to start without real passwords. Docker sets it. |
| 8 | Medium | Uploads: a `..` or empty name gave a 500, there was no size cap, and **a same-name upload overwrote earlier footage**. | Extension allow-list, `SENTINEL_MAX_UPLOAD_MB`, and auto-suffix instead of overwrite. |
| 9 | Medium | A password change didn't log out existing sessions. | It now revokes them. |
| 10 | Low | `/docs` and `/openapi.json` were public, CORS was `*`, there were no security headers, and the public lead form had no rate limit. | Production hides the docs and sends no CORS header by default. nosniff, `X-Frame-Options: DENY`, no-referrer and no-store headers added. 10 leads/IP/hour. |

**False positives checked and dismissed:**
- 18 bandit "SQL injection" hits. Only constant strings are interpolated; user values are parameterized.
- The principal role reaching search and "mark my notifications read" is by design.

### Still open (need a person, not code)
1. **License signing key.** The embedded Ed25519 public key belongs to a **development** key in `dev_keys/` (per the code's own comment). Before go-live, generate the production key pair on a controlled machine, embed its public half, and keep the private half off developer laptops. The crypto itself (Ed25519 verification) is sound.
2. **TLS.** The server speaks plain HTTP, and tokens and footage cross the LAN unencrypted. Put it behind a TLS reverse proxy (nginx or Caddy) at every site.
3. **No CSP yet.** The dashboard uses inline scripts, so a Content-Security-Policy needs nonces first.

The lockout is per username, so an attacker can lock an admin out for 5 minutes. Per-IP limits at the reverse proxy would fix that.

---

## 2. API and feature tests (live server)

| Test | Result |
|---|---|
| Every GET route as developer and as principal (`security/api_smoke_test.py`) | Before: **9 routes returned 500** on a fresh install (`no such table: events`: events, heatmap, trajectory, cross-camera, zone flow, headcount series …). After: 0 errors (58 × 200, the rest the expected 403/404/422). |
| End to end (`security/api_e2e_test.py`): upload a UR Fall clip as tech → process → play | It processed a 6 s clip in 12 s on CPU. The footage returns 401 without login and 200 with it. A re-upload creates `_1` and doesn't overwrite. NL search answers. |
| Production mode | Refuses to start without passwords. `/docs` returns 404, default passwords are refused, and no CORS header is sent to foreign origins. |

---

## 3. Production-tier features (zones, lines, occupancy, motion gating)

These are sold as Production, but **had no automated tests**, against the rule in `FEATURE_STATUS.md`. `test_zones_lines.py` now covers:
- polygon membership, including a concave corner that a bounding-box check would get wrong
- zone entry and staying sessions
- occupancy alerts firing once and re-arming
- line-crossing direction, with no count for standing on the line
- the motion-gate fail-safe (no motion source means always decode, so a fall is never skipped)

**Bug found:** restricted-zone and after-hours alerts had **no de-duplication**. A detection gap over 3 s closes the zone session, and with about 35 % detector recall that happens all the time. So **one person loitering in a restricted area raised an alert + snapshot + principal notification every few seconds.** Alerts are now one per (camera, zone, person, type) per `ZONE_ALERT_COOLDOWN_S` (60 s).

`zone_logic.py` is dead code (never imported). The live logic is in `event.py`.

---

## 4. Accuracy

All datasets are research / non-commercial. **These numbers are for internal use only.**
Each tuned setting was chosen on a dev split and scored once on a held-out split.

### 4a. Person detection + tracking: MOT17 train (7 sequences, 960×540)
`python -m evaluation.score_mot score` runs the live detector and tracker at the live frame stride (2).

| Held-out sequences (05, 10, 11, 13) | Recall | Precision | MOTA | IDF1 | ID switches |
|---|---|---|---|---|---|
| **Today** (yolov8n, 640 px, conf 0.45) | **35.3 %** | 94.0 % | 31.7 % | 37.7 % | 271 |
| 960 px, conf 0.25 (best on dev, recommended) | **40.1 %** | 92.3 % | **35.2 %** | **39.5 %** | 322 |
| 1280 px, conf 0.1 (best on dev, overfit) | 40.8 % | 88.5 % | 33.6 % | 39.5 % | 379 |

- **What it means:** when the system reports a person, it is right 92–94 % of the time. It **misses most people in crowds**, though: headcounts read low, occupancy alerts fire late, and short appearances are lost. MOT17 is harder than a school corridor (dense street crowds, heavy occlusion), so expect better on site. That still needs to be measured on site footage.
- **Settings alone top out near 40 %.** The real lever is a bigger detector (yolov8s/m, or a person-specific model) on GPU.
- The new knobs are `DETECTOR_IMGSZ` and `DETECTOR_CONF`. Defaults are unchanged.

**Round 2: larger detectors** (official Ultralytics weights, conf 0.25). Chosen on dev (MOT17-02/04/09), then scored once on held-out:

| Dev sequences 02 / 04 / 09 | Recall | Precision | MOTA | IDF1 |
|---|---|---|---|---|
| yolov8n 640 / conf 0.45 (today) | 27.2 % | 95.6 % | 25.7 % | 37.3 % |
| yolov8n 960 | 37.3 % | 94.3 % | 34.8 % | 48.2 % |
| **yolov8s 960** | **43.8 %** | 92.2 % | **39.9 %** | **53.7 %** |
| yolov8s 640 | 33.4 % | 94.7 % | 31.4 % | 45.2 % |
| yolov8m 640 | 30.0 % | 93.6 % | 27.8 % | 41.0 % |
| yolo11n / 11s / 11m 640 | 24–25 % | 93–94 % | 22–23 % | 35 % |

| **Held-out** sequences 05 / 10 / 11 / 13 | Recall | Precision | MOTA | IDF1 | ID switches |
|---|---|---|---|---|---|
| yolov8n 640 / conf 0.45 (today) | 35.3 % | 94.0 % | 31.7 % | 37.7 % | 271 |
| yolov8n 960 / conf 0.25 | 40.1 % | 92.3 % | 35.2 % | 39.5 % | 322 |
| **yolov8s 960 / conf 0.25** | **44.1 %** | 91.5 % | **38.2 %** | **43.9 %** | 374 |

- **Input resolution matters more than model size here.** MOT17's people are small, so yolov8m at 640 loses to yolov8s at 960. The yolo11 family underperforms yolov8 on this data.
- **Enable it with** `DETECTOR_WEIGHTS=models/yolov8s.pt DETECTOR_IMGSZ=960 DETECTOR_CONF=0.25`.
- **CPU cost [Certain], measured on an idle 4-core box:** yolov8s 960 gives 5.0 analysed frames/s in total vs 16.3 for today's yolov8n 640. That's **about 3.2×**, so roughly 1.7 cameras per box instead of 5 at live's 3 frames/s. It's for the GPU box.
- **The detector already fed ByteTrack's low-confidence recovery pass nothing.** The detector filtered at 0.45, and ByteTrack's second association only uses detections between 0.1 and 0.45. A lower `DETECTOR_CONF` re-enables that pass, which is part of why conf 0.25 helps without many new false tracks: new tracks still need a confidence of at least 0.55.
- **Licence [Certain].** Ultralytics YOLO models and the library are **AGPL-3.0**. Shipping them in a closed commercial product needs an Ultralytics Enterprise licence, or a detector under a permissive licence. This applies to today's yolov8n too.

### 4b. Fall detection: UR Fall (30 falls, 40 activity clips)
| | Held-out falls | All falls | Activity clips with a false alarm |
|---|---|---|---|
| v1 (**shipped default**) | 0/15 | **0/30** | 0/40 |
| v2 (`FALL_DETECTOR=v2`) | **4/15** | 18/30 | 0/40 |

- **v1 can't fire on a fall in place** (geometry), and its window is 0.27 s at 30 fps.
- **v2 fixes:**
  - a time-based window;
  - height collapse plus head-drop checks;
  - history keyed on Global ID, because ByteTrack re-spawns the track mid-fall;
  - lighter smoothing.
- **Most held-out misses are people who end up below the frame edge**, which is the dataset's 1 m-high camera.
- **With the recommended 960 px / conf 0.25 detector,** v2 catches 11/15 dev and **6/15 held-out** fall clips. That's 17/30 in all, with 0/40 activity clips alerting. At the event level it scores 16 TP, 1 FP (an extra alert inside a fall clip), recall 53 % and precision 94 %.
  - Held-out goes up from 4 to 6 and dev goes down from 14 to 11.
  - v2's thresholds were tuned at 640 px, and with n = 15 neither change is statistically meaningful.
  - **Detector size doesn't solve falls. Retuning v2 on more footage (or site footage) does.**

**Round 2: v3** (`FALL_DETECTOR=v3`), tuned on dev falls 1–15 plus activity clips. Held-out falls 16–30 were scored once, with the rules frozen:

| Default detector (yolov8n 640) | Dev 1–15 | **Held-out 16–30** | All 30 | False alarms, 40 activity clips |
|---|---|---|---|---|
| v1 (shipped default) | 0 | 0 | 0 | 0 |
| v2 | 14 | 4 | 18 | 0 |
| **v3** | **15** | **5** | **20** (recall 67 %, CI 49–81 %) | **0** (precision 100 %) |

- **v3 = v2 plus a "bottom-edge exit" path,** for a person who falls toward the camera. The box never turns horizontal, and the body leaves through the bottom of the frame. The rule: the person was standing, the head dropped at least 50 % of body height within 0.6 s, and the box reached the bottom edge.
  - It fired in 8 clips and caught held-out fall-19 and dev fall-07, which v2 missed.
  - The 0.6 s limit comes from dev: fall-07 took 0.40 s, while a man deliberately getting down onto the floor (adl-32) took 0.80 s and had triggered it at 0.8 s.
- **A pose-confirmed path failed on dev and is off** (`FALL_V3_POSE=1` to opt in). It caught no extra fall and fired on a man bending over to pick something up (adl-05). Torso angle alone can't separate bending from a fallen torso.
- **The 10 held-out misses:**
  - **3 falls from a chair** (18, 20, 26): box geometry can't separate these from sitting down.
  - **7 falls toward the camera** that end below the frame edge (21–23, 25, 27–29): the detector loses the person before the rule can fire.
- **With the yolov8s 960 detector,** v3 catches 14 dev and **7 held-out** falls (21/30), with **1 false alarm** in 40 activity clips (adl-22).
  - It recovered held-out falls 20, 21 and 23, where the bigger detector keeps the person, and lost dev fall-09 and held-out fall-30.
  - The false alarm came from the v2 rule: the box turned horizontal with no drop.
  - With n = 15, 5 → 7 held-out isn't statistically meaningful.
- **[Likely] More hand-written rules on 15 clips won't close the gap.** It needs a model trained for falls, or labelled footage from the school's own cameras, which are usually mounted higher than UR Fall's 1 m camera.

### 4c. Not measured, and why
| Feature | Blocker | What's needed |
|---|---|---|
| Cross-camera Re-ID | No multi-camera dataset is reachable (Market-1501, DukeMTMC, WILDTRACK are behind Google Drive / Kaggle / EPFL). §4d measures within-camera identity instead. | Two cameras on site, a corridor hand-off, 30 min labelled |
| Running, loitering timing | No public dataset matches | 2–3 h of labelled site footage via `evaluation.score_events` |
| Violence / altercation | RWF-2000 needs a request form | Request access, or use site footage |
| Dress code | Hard-coded 3 RGB colours | The school's uniform colours, then site footage |
| NL search | No coverage list | A list of 50–100 real staff questions with expected answers |

### 4d. Re-ID (round 2): `evaluation/score_reid.py`
OSNet x1.0 trained on MSMT17, as ONNX. This is a public third-party conversion (PINTO0309) of the MIT-licensed torchreid weights, because the official weights are on Google Drive. **For production, use your own `models/osnet_x1_0.onnx` and check it scores the same here.**

**Embedding quality.** MOT17 ground-truth people across 7 sequences: 183 identities, 1 crop per second, up to 12 per identity. Queries look ≥ 2 s ahead, with every other sequence as distractors. Pairs are the ones the live matcher compares (same camera, 1–20 s apart).

| | Colour fallback | OSNet ONNX |
|---|---|---|
| Rank-1 / mAP | 45 % / 41 % | **77 % / 75 %** |
| ROC-AUC | 0.89 | **0.985** |
| Median similarity, same / different person | 0.97 / **0.87** | 0.76 / 0.36 |
| Different-person pairs above the old fixed 0.80 cut-off | **85 %** | 0.04 % |
| Same-person pairs kept at a 1 % false-match rate (cut-off) | 45 % (0.97) | 82 % (0.63) |

**Three matcher bugs, fixed in `REID_MATCHER=v2`, now the default:**
1. **The threshold setting was dead.** The backend-aware `REID_SIMILARITY_THRESHOLD` was computed and printed, but matching used hard-coded 0.80 / 0.55 for every backend, including the colour fallback, whose different-person median is 0.87.
2. **The oldest identity won.** The strong-match stage returned the first identity over 0.80, i.e. the oldest, not the most similar.
3. **Two people on screen could share one Global ID.** A new track matched onto a visible person's ID kept it for as long as both tracks lived.

**End to end** (detector → ByteTrack → identity manager, scored on the Global ID):

| Held-out sequences 05 / 10 / 11 / 13 | IDF1 | ID precision | ID switches | Frames where 2 visible people share a GID |
|---|---|---|---|---|
| Tracker alone (no Re-ID) | 37.7 % | 69.1 % | 271 | n/a |
| Colour fallback, old matcher | **18.3 %** | 42.1 % | 192 | 872 |
| Colour fallback, new matcher | 35.3 % | 65.5 % | 209 | 90 |
| OSNet, old matcher | 38.0 % | 73.8 % | 191 | 367 |
| **OSNet, new matcher (default)** | 37.9 % | 71.2 % | 206 | **183** |

(Dev sequences 02 / 04 / 09 show the same pattern: fallback old 19.7 % → new 37.5 %; OSNet old 36.7 % → new 37.7 %; tracker alone 37.3 %.)

- **[Certain] Any site running without the OSNet file, or with `REID_DEFERRED=1`, was merging different people under one ID.** That corrupts person search, trajectories and per-person alerts. The new matcher stops it.
- **[Certain] With OSNet, the old and new matchers are equivalent on IDF1.** The new one halves shared-ID frames but has slightly more ID switches. The remaining shared-ID frames come from two *established* tracks holding one ID, which this fix doesn't cover.
- **[Likely] Within one camera, Re-ID adds little over ByteTrack.** Its value is cross-camera hand-off, which is still unmeasured.
- **The OSNet file must be present.** Without it, Re-ID now does no harm but adds no value either.

---

## 5. Real-time performance (this CPU box only)

`python -m evaluation.perf_benchmark` runs the real `_process_camera_frame` per camera thread, sharing one detector as live does, on a crowded street scene. `--batched` uses live's `BatchInferenceManager`.

| Path | Cameras | Total frames/s | Per camera | Latency p50 / p95 |
|---|---|---|---|---|
| Direct, 640 px | 1 / 2 / 4 | 19.2 / 19.9 / 19.8 | 19.2 / 9.9 / 5.0 | 50/63 · 99/121 · 199/229 ms |
| Direct, 960 px | 1 / 2 / 4 | 12.0 / 12.6 / 12.0 | 12.0 / 6.3 / 3.0 | 82/99 · 154/186 · 326/367 ms |
| Batched (live path), 640 px | 1 / 2 / 4 / 8 | 13.2 / 16.8 / 15.3 / 18.0 | 13.2 / 8.4 / 3.8 / 2.25 | … 439/539 ms at 8 |

- **The box tops out at about 15–20 analysed frames/s in total, however many cameras are attached.** At live's default of 3 analysed frames/s per camera, that's **about 5 cameras per 4-core box** (about 4 at 960 px).
- CPU use stays near 200 % of 400 %. PyTorch already uses all 4 threads; the rest of each frame (tracking, Re-ID, zones, event logging) is single-threaded Python.
- On CPU, batching adds no capacity. It's built for the GPU.
- **GPU capacity is the open question for the 300-camera school.** Run `gpu_benchmark.py` and this benchmark on the RTX laptop (lever ⑤, cross-camera batching, depends on that answer).

**Round 2, clean timings** (idle box, 1 / 4 cameras): yolov8n 640 = 16.3 / 15.9 frames/s total, p50 59 ms; yolov8s 960 = 5.0 / 5.3 frames/s total, p50 195 ms.
OSNet ONNX Re-ID costs **161 ms per crop** on this 4-core CPU (fallback: 0.27 ms). The live path only embeds new tracks and every 5–30 frames, so the median added cost per frame was 0.7–5 ms. A frame where several new people appear pays about 160 ms per person.

**Hot-path logging:** `PersonTracker` printed 4+ lines per frame plus one per track, and Re-ID one per person per frame plus one per match candidate. Both are now behind `SENTINEL_VERBOSE_TRACKING=1`.

## 6. Reliability

| Test | Result |
|---|---|
| Cross-camera batching | **A race dropped frames silently.** The batch thread exited when the queue emptied, so a frame submitted in that instant waited 2 s and got **zero detections**, a potential missed fall. Reproduced, fixed (a persistent loop plus a direct-detect fallback) and tested. |
| 10-min single-camera run | **No memory leak.** RSS rose to about 1.14 GB in 4 min, then held flat. Throughput read lower (15.6 fps) because the run overlapped other jobs. |
| Memory per camera | About +60–100 MB RSS per added camera (1.04 → 1.40 GB from 1 to 8). |
| Not done | A 24–72 h soak on real RTSP streams, camera disconnect/reconnect, disk-full behaviour, DB growth over weeks, and backup/restore on the production DB size. |

Known growth risk: `event.sessions[*]["frames"]` appends every frame number for as long as a person stays in a zone. That's unbounded for someone stationary for hours. It's small (tens of KB per hour), but worth capping.

---

## 7. What to do before go-live, in order

1. **Merge PR #7.** It contains all the fixes above.
2. **Set `SENTINEL_PRODUCTION=1`** with real passwords, put TLS in front, and swap the license signing key.
3. **Decide the detector:** yolov8s / 960 px / conf 0.25 gives +9 recall points on held-out MOT17, at several times the CPU cost (§5). It's a GPU-box setting. **Resolve the AGPL licence first.**
4. **Make fall v3 the default** (v1 detects 0/30, v3 20/30 with 0 false alarms), after one named person signs off per `FEATURE_STATUS.md`.
5. **Ship `models/osnet_x1_0.onnx` with every install.** Without it, Re-ID is the colour fallback.
6. **Run the GPU benchmarks** to size the 300-camera deployment.
7. **Label 2–3 h of site footage** (falls staged safely, corridor traffic) and score detection, falls, loitering and running with `evaluation.score_events`. Public datasets can't stand in for the school's own cameras.
8. **Measure cross-camera Re-ID** on two site cameras with a labelled hand-off.
9. **Run a 72 h soak** on the production hardware with real streams.

## Reproduce
```
python -m unittest test_auth test_zones_lines test_live_batching test_fall test_licensing test_reid \
  test_evaluation test_integrity test_summary_grounding test_item_handling test_backup_restore \
  test_search_citations test_running test_pose_verify test_motion_delta test_event_graph test_anomaly_detector
python -m evaluation.datasets.urfall download|rgb|labels --dest data/urfall
python -m evaluation.run_benchmark --videos data/urfall/rgb --gt data/urfall/labels.csv --fps 30
python -m evaluation.score_mot download|score --dest data/mot17
python -m evaluation.perf_benchmark --video data/mot17/videos/MOT17-09.webm --cameras 1,2,4 [--batched]
python -m evaluation.score_reid crops --backends fallback,onnx --onnx models/osnet_x1_0_msmt17.onnx
python -m evaluation.score_reid e2e --backend onnx --seqs MOT17-05,MOT17-10,MOT17-11,MOT17-13
# with a dev server on a scratch DB:
python security/api_attack_test.py ; python security/api_smoke_test.py ; python security/api_e2e_test.py
```
