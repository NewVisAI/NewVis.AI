# Production readiness report: Sentinel / NewVis.AI

**Date:** 2026-12-29 · **Branch:** `claude/confident-pasteur-u29fv6` (PR #7) · **Test box:** 4-core CPU, no GPU, Linux, Python 3.13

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
| Person detection + tracking | **Not ready** | It finds about 4 in 10 people in crowded scenes (MOT17 recall 35–40 %). Every count-based feature inherits this. |
| Fall detection | **Not ready** | The shipped rule detected 0 of 30 real falls. v2 detects 18/30, but only 4/15 on held-out clips. |
| Cross-camera Re-ID | **Unmeasured** | The production model (OSNet ONNX) and a Re-ID dataset weren't available. |
| Real-time capacity | **Not ready on CPU** | About 5 cameras per 4-core box. A 300-camera school needs the GPU numbers, which are still pending. |
| Reliability | **Partial** | No leak in 10 min, and a frame-dropping race is fixed. A 24–72 h soak hasn't been done. |

Unit tests: **131 pass** (14 modules before this work; 4 added: `test_auth`, `test_zones_lines`,
`test_live_batching`, plus new cases in `test_fall` and `test_reid`).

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
- **Settings alone top out near 40 %.** The real lever is a bigger detector (yolov8s/m, or a person-specific model) on GPU. Only `yolov8n.pt` is available here.
- The new knobs are `DETECTOR_IMGSZ` and `DETECTOR_CONF`. Defaults are unchanged.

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

### 4c. Not measured, and why
| Feature | Blocker | What's needed |
|---|---|---|
| Cross-camera Re-ID (OSNet) | `models/osnet_x1_0.onnx` isn't in the repo, and Market-1501 / DukeMTMC are behind Google Drive / Kaggle sign-ins. This box ran the colour-histogram fallback. | Upload the ONNX file plus a Re-ID set, and `evaluation.metrics.reid_metrics` scores it (CMC, mAP). |
| Running, loitering timing | No public dataset matches | 2–3 h of labelled site footage via `evaluation.score_events` |
| Violence / altercation | RWF-2000 needs a request form | Request access, or use site footage |
| Dress code | Hard-coded 3 RGB colours | The school's uniform colours, then site footage |
| NL search | No coverage list | A list of 50–100 real staff questions with expected answers |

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
3. **Decide the detector:** 960 px / conf 0.25 (`DETECTOR_IMGSZ`, `DETECTOR_CONF`) gives +5 recall points for about 40 % less CPU capacity. On GPU, try yolov8s/m.
4. **Make fall v2 the default** (v1 detects 0/30), after one named person signs off per `FEATURE_STATUS.md`.
5. **Run the GPU benchmarks** to size the 300-camera deployment.
6. **Label 2–3 h of site footage** (falls staged safely, corridor traffic) and score detection, falls, loitering and running with `evaluation.score_events`. Public datasets can't stand in for the school's own cameras.
7. **Measure Re-ID** once the ONNX model and a dataset are available.
8. **Run a 72 h soak** on the production hardware with real streams.

## Reproduce
```
python -m unittest test_auth test_zones_lines test_live_batching test_fall test_licensing test_reid \
  test_evaluation test_integrity test_summary_grounding test_item_handling test_backup_restore \
  test_search_citations test_running test_pose_verify test_motion_delta test_event_graph test_anomaly_detector
python -m evaluation.datasets.urfall download|rgb|labels --dest data/urfall
python -m evaluation.run_benchmark --videos data/urfall/rgb --gt data/urfall/labels.csv --fps 30
python -m evaluation.score_mot download|score --dest data/mot17
python -m evaluation.perf_benchmark --video data/mot17/videos/MOT17-09.webm --cameras 1,2,4 [--batched]
# with a dev server on a scratch DB:
python security/api_attack_test.py ; python security/api_smoke_test.py ; python security/api_e2e_test.py
```
