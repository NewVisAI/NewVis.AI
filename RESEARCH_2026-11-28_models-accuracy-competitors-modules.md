# Research Dossier — Models, Accuracy, Competitors & Module Map

**Date:** 2026-11-28 · **Scope:** model selection, accuracy/"feel" levers, Indian + global competitive landscape, and a code-grounded module-by-module improvement map for NewVis AI / Sentinel.

**How this was built:** three parallel research passes (competitor landscape, model/accuracy research, full module inventory) plus a direct read of the core pipeline modules (`detector.py`, `tracker.py`, `fall_detector.py`, `inference_config.py`, `zone_logic.py`, `live_analytics.py`). Confidence is tagged per claim: **[Certain]** = verified in code or hard-cited; **[Likely]** = strong inference; **[Guessing]** = gap-filling. External model numbers are vendor-reported unless noted and must be re-measured on your own hardware/footage before you commit capacity or ship claims.

---

## 0. Read this first — the one urgent thing

**There is a confirmed missed-fall bug.** `live_analytics.py:471-473` — every per-camera analytics thread calls `reset_runtime_state()` + `reset_running_state()` + `reset_fall_state()` at startup. Those reset functions clear **process-global** dicts (in `fall_detector.py`, `running.py`, `event.py`) that are shared across *all* cameras. So starting — or restarting — any camera wipes every other camera's in-progress fall/running/session state. Because the reader recycles its capture every 15 minutes, cameras do restart in normal operation. A person mid-fall on camera 1 (an 8-frame detection window + 3s stillness confirm) can have their state erased the moment camera 2 (re)starts. **[Certain — read the code.]**

This violates the project's own safety rule in CLAUDE.md. **Fix:** make the three resets run **once per process**, not once per worker (guard with a module-level `_initialized` flag, or move them to `prewarm()`/`start()` before any worker launches). This is a small change with a safety-critical payoff and should jump the queue ahead of every model and accuracy idea in this document.

---

## 1. Model selection — the commercial-safe decision

You told me models must be **commercial-safe (no AGPL)**. That single constraint decides the whole model section, because it eliminates your current detector and pose model.

### 1.1 License verdict (verified against upstream repos where marked ✓)

| Component | Current model | License | Verdict for a closed-source commercial product |
|---|---|---|---|
| Detection | YOLOv8n | **AGPL-3.0** | **BLOCKED** — needs paid Ultralytics Enterprise |
| Pose (fall verify) | yolov8n-pose | **AGPL-3.0** | **BLOCKED** |
| Tracking | ByteTrack (supervision) | **MIT** ✓ | **SAFE** |
| Re-ID | OSNet / torchreid | **MIT** ✓ | **SAFE** |

**The migration is bounded to two components.** Your tracker and Re-ID are already clean. Only the detector and the fall-verification pose model are copyleft blockers. Crucial detail: **AGPL covers the weights the training code produces, and models you fine-tune yourself stay AGPL** — you cannot retrain your way out of it. Served to schools over a network, the AGPL network clause triggers source-disclosure obligations. **[Certain — this is how AGPL-3.0 works; the Ultralytics line v8/v10/v11/v12/YOLO26 is all AGPL-3.0.]**

### 1.2 Two clean paths

- **Path A — buy Ultralytics Enterprise.** Zero migration; keep YOLO26n (the best CPU detector on paper) + yolo-pose. **Downsides:** no public price (custom quote), and reported terms require you to *cease distribution / archive the product if you stop renewing* — a poor fit for an early-stage startup. Recurring cost + lock-in. **[Likely — terms are forum/vendor-sourced; read the actual Enterprise agreement with counsel.]**
- **Path B — migrate to permissive models.** $0, permanent, no renewal risk. Bounded effort (detector + pose only). **Recommended for a startup.**

### 1.3 Recommended commercial-safe stack (Path B)

| Stage | Pick | License | Notes |
|---|---|---|---|
| Detection (CPU, now) | **RTMDet-tiny** (first choice) or **YOLOX-s** (safe fallback) | Apache-2.0 | RTMDet-tiny ~41 mAP, efficiency-designed — but **its CPU latency on your 8-core box is unverified; benchmark before committing.** YOLOX-s (~40 mAP) is older but proven CPU-deployable with mature ONNX/OpenVINO tooling. |
| Detection (GPU, later) | **RF-DETR-S** or **D-FINE** | Apache-2.0 | GPU-class (30M+ params, transformer) — premium-accuracy tier for the RTX box, not CPU. Avoid RF-DETR Atto/Femto/Pico/XL (restrictive Platform license). |
| Pose (fall verify) | **RTMPose** (if you adopt MMDetection/MMPose) or **MoveNet-Thunder** (lightest standalone) | Apache-2.0 | Removes the AGPL blocker on your most safety-critical path. RTMPose pairs with RTMDet for one Apache-2.0 toolchain. |
| Tracking | **BoT-SORT** (GMC on, ReID off) | MIT ✓ | See §1.4. Already-clean upgrade from ByteTrack. |
| Re-ID | keep **OSNet**; **FastReID** if you want a stronger backbone | MIT / Apache-2.0 | No rush to replace; gains come from post-processing (§2.4). |

**Avoid:** YOLO-NAS (weights are non-commercial + project unmaintained), YOLOv7/v9 (GPL-3.0), StrongSORT & original SORT/DeepSORT (GPL-3.0), OpenPose (non-commercial). **[Certain for licenses marked ✓; CONDITIONAL — verify each repo's LICENSE file before shipping, and get counsel to confirm.]**

**Cost of Path B:** roughly **0–4 mAP below YOLO26n** depending on which detector lands on CPU — and **fully recoverable by domain fine-tuning (§2.1)**, which you should do regardless. Engineering: detector swap = medium (new inference wrapper + ONNX export + re-tune conf/NMS + re-validate behaviours); pose swap = low-medium (re-map fall feature extraction to the new skeleton — safety-critical, re-validate on fall footage); tracker/Re-ID = zero.

### 1.4 Tracking detail

All of ByteTrack / OC-SORT / BoT-SORT / Deep OC-SORT cluster at **63–65 HOTA on MOT17** — no night-and-day accuracy gap; the choice is about *robustness source* and *cost*. **BoT-SORT's camera-motion compensation (GMC)** is the practically relevant feature for CCTV (wind-wobble, PTZ, mounting vibration) and cuts ID switches ByteTrack suffers. Run it **ReID-off** on CPU — appearance association in the tracker multiplies per-frame cost and you don't want that at 300 cameras. Cleaner within-camera tracklets then feed your Re-ID layer better crops (a compounding benefit). The tracker is single-camera; cross-camera identity stays your Re-ID layer's job. **[Likely — HOTA figures author-reported under differing protocols; validate on your footage.]**

---

## 2. Accuracy levers — what actually moves the needle

**The uncomfortable part of your framing:** "pick better models" is the *smaller* lever. A model swap is a one-time step-up; adapting to your domain beats it. Ranked by gain-per-effort:

### 2.1 Domain fine-tuning on YOUR footage — the biggest lever, full stop
COCO → school-CCTV is a large domain shift: oblique camera angles, mounting height, low resolution, crowding, and near-identical **uniforms**. A few thousand labelled boxes from your actual cameras typically beats jumping to a bigger architecture, and it lifts *everything downstream* — cleaner detections → better tracks → better Re-ID crops → fewer behaviour false alarms. It also recovers the small mAP delta from migrating off AGPL. Your `TEST_PLAN.md` already points here; this is the effort that pays twice (proves accuracy *and* improves it). **[Certain — domain adaptation is the standard dominant lever for CCTV; the exact gain is footage-dependent.]**

### 2.2 Confidence + NMS-IoU tuning, per class and per camera — nearly free
Your detector hardcodes `conf > 0.45` in two places (`detector.py:64,94`) instead of reading config. Set confidence from a PR curve on your own footage, not a default. Raise NMS-IoU (~0.5→0.8) for crowded scenes — students cluster, which is exactly where default NMS over-suppresses. This is also a primary "feel" lever (§3). **[Likely.]**

### 2.3 Calibration + hard-negative mining
Detector confidences are mis-calibrated (notable box-size bias). Per-class temperature/isotonic calibration (~+0.5 AP reported) makes your displayed confidence numbers *mean something* — which matters for operator trust (§3) and for setting alert thresholds. Then mine your own false positives (shadows, reflections, posters, bags, mannequins) and add them as negatives in fine-tuning — this directly kills the specific nuisances that make operators distrust the system. **[Likely.]**

### 2.4 Re-ID: post-processing beats backbone-swapping (and suits your deferred mode)
OSNet (2019) is dated but light and MIT-clean — no rush to replace. The cross-camera gains live in post-processing, which fits your `REID_DEFERRED` on-demand search path perfectly (latency-tolerant):
1. **k-reciprocal re-ranking** — training-free Jaccard re-rank; the standard retrieval accuracy boost.
2. **Camera-aware re-ranking (CA-Jaccard)** — plain k-reciprocal is dominated by intra-camera neighbours in a 300-camera gallery; build separate intra/inter-camera lists.
3. **Spatio-temporal gating — your single highest-value, lowest-effort Re-ID win.** A school has a *fixed, knowable camera graph*. You already have `camera_registry.transit_seconds()`. Encode plausible camera-to-camera travel times and **reject matches that violate them**. Temporal priors give the largest measured gains in the literature (+10% to +37% mAP, dataset-specific). This also helps with the uniform problem — appearance alone can't separate students, but "this person physically could not have gotten from cam 3 to cam 19 in 2 seconds" can.
4. **Gallery hygiene** — multiple quality-weighted embeddings per global ID; prune blurry/tiny/truncated crops before they poison the gallery; age out stale tracklets (same instinct as your `summary_manager` recency window).

For a stronger backbone later, **FastReID (Apache-2.0)** is the commercial-safe path, and **CLIP-ReID / SOLIDER** (vision-language pretraining measurably bridges the surveillance domain gap, ~75.8→86.7 mAP on MSMT17 with re-ranking) can run as an **offline/deferred matcher on the GPU box** — verify their *weight* licenses first. **[Likely; benchmark numbers near-saturated on clean data and won't reflect occluded low-res school CCTV — validate on your own camera pairs.]**

### 2.5 Skip for live: TTA and ensembling
2–3× inference cost for a small gain — not viable at 300 cameras on CPU. Good use: run heavy TTA *offline* to auto-label frames for §2.1. **[Certain.]**

---

## 3. The "feel" — making it trustworthy, not annoying

You asked about the "feel" of the system. Perceived quality is dominated by **alert precision and latency consistency, not raw mAP.** An operator who gets three false fall alerts stops trusting all of them. None of this needs a model change:

- **Temporal debounce / persistence on every alert.** Require an event to hold N frames/seconds before firing — you already do this for summaries (`SUMMARY_WINDOW_MINUTES`); apply the same philosophy to live alerts. Single biggest "feel" win, ~free. Tune N per event (loiter can be slow; fall fast-but-voted).
- **Hysteresis / dual thresholds.** Fire at a high confidence, clear at a lower one, so alerts don't flicker on/off at the boundary. Kills the "machine-gun alert" effect.
- **Per-event precision/recall bias, documented.** Safety events (fall, intrusion) → bias **recall**, accept more false alarms (a miss is unacceptable). Nuisance events (loiter, running) → bias **precision**, suppress hard (operators tune out noise). Make it an explicit product decision per event, in your FEATURE_STATUS tiering.
- **Latency consistency > peak speed.** A steady 1–2s glass-to-alert feels better than sometimes-instant/sometimes-8s. Monitor **p95**, not mean. Motion gating + sub-stream help here. (Note: the NMS-free low-tail-latency head is a YOLO26/AGPL feature; RTMDet/YOLOX use NMS, so lean on motion gating + sub-stream for consistency instead.)
- **Show a calibrated confidence + a reason + a thumbnail.** "Fall — person horizontal 4.2s in Zone B" + a crop builds far more trust than a bare red alert. Requires §2.3 calibration so the number is honest.
- **Alert grouping / cooldown.** One person loitering shouldn't emit an alert per second — collapse into one ongoing event, escalate only on change.
- **Operator dismiss/confirm** feeds §2.3 hard-negative collection — closes the loop between "feel" and accuracy.

Trustworthy = few false alarms, honest confidence, consistent low latency, explainable reasons. The debounce + hysteresis + per-event policy is the cheapest, highest-impact "feel" work there is. **[Certain — this is well-established for operational surveillance UX.]**

---

## 4. Competitive landscape & positioning

**Caveat up front:** all vendor capability/accuracy claims below are self-reported; **no independent accuracy benchmarks exist publicly for any of these companies** — which is itself an opportunity (§4.4). Funding figures conflict across aggregators.

### 4.1 Your actual competitors are the small ones, not the big names
The well-funded Indian players are gov/retail/traffic-first with "education" bolted on — **not** your head-to-head:

| Company | Focus | Why not a direct rival |
|---|---|---|
| Staqu (JARVIS) | Prisons/police, video+audio | Surveillance-state positioning; not school-focused; little recent momentum |
| Wobot.ai | QSR/retail ops compliance | Adjacent, not safety |
| Awiros | CV "OS" + app marketplace | Platform play, not a school product |
| Videonetics | Full VMS + analytics + FR | Heavyweight incumbent; **real campus credential (IIT Delhi)** — watch them |
| AllGoVision | Analytics layer on Milestone/Genetec | VMS-agnostic enterprise tool |
| Vehant (OKEAN) | Screening HW + traffic/smart-city | Best-funded Indian pure-play (~$9M, 2025); government-heavy |

Your **direct** rivals are sub-scale, thin-tech school startups: **Mikshi AI** (campus safety analytics — the closest feature match), **Sajag AI** (daycare, claims 91.7% self-reported, riding the Jan-2024 creche-CCTV mandate), **CamfyVision** (lost-child + school-bus notifications), plus ShepHertz, Graymatics, Senrysa. That's a winnable field. **[Likely — all marketing-page evidence; verify they operate at scale before treating as competitors.]**

### 4.2 Global benchmarks to learn from (not sell against in India yet)
- **ZeroEyes** — gun detection only, **every alert human-verified** by a 24/7 ops center before dispatch. That human-in-the-loop is why schools trust it. Lesson: don't try to match weapon-detection trust with an unverified algorithm.
- **Verkada** — $5.8B, full cloud suite, but hardware lock-in and *no* native weapon detection (schools bolt on ZeroEyes). 
- **Ambient.ai** — camera-agnostic, and shipping **"Pulsar," an edge Vision-Language Model** for physical security. This is the frontier signal (§4.3).
- **Frigate** (MIT, self-hosted NVR) — closest to your privacy-local ethos, but object-detection only: **no cross-camera Re-ID, no behaviour analytics, no multi-site**. That gap *is* your product space.
- **BriefCam** — the benchmark for forensic video search + summarization UX.

### 4.3 Your three defensible edges
1. **Cross-camera Re-ID as a first-class feature.** Almost no Indian overlay player offers real "follow this person across campus." Your `REID_DEFERRED` on-demand matching is a smart cost/accuracy design for exactly this.
2. **Privacy-local, on-prem, CPU.** Matches Frigate's ethos but with the safety analytics Frigate lacks, dodges Verkada's hardware lock-in, and — under India's **DPDP Act** — sidesteps the cloud-face-recognition privacy risk that dogs most Indian school vendors. For schools nervous about children's footage in the cloud, this sells.
3. **Honest, measured accuracy.** Nobody in this market publishes real false-positive/negative numbers. Your "Beta until labelled footage gives a number" discipline can become a *marketing weapon*, not just engineering hygiene (§4.4).

### 4.4 Five gaps in the Indian market
1. A **purpose-built, privacy-first school safety product** (not a repurposed city/retail overlay).
2. **Published, independently-validated accuracy** — a total vacuum; be the vendor that shows measured numbers.
3. **Regulatory tailwind, few compliant products** — Jan-2024 creche CCTV mandate + DPDP Act reward an on-prem, minimal-retention, auditable design; most rivals push cloud FR (the exact privacy risk).
4. **Genuine fall / medical-emergency detection** — rarely a headline feature among Indian vendors; it's one of your core events.
5. **Affordable commodity-edge deployment** for Tier-2/3 schools where Verkada and GPU products are unaffordable — *provided you prove the CPU throughput story* (your pending `gpu_benchmark.py`).

### 4.5 Where you can lose
- **Weapon detection is table-stakes in the US and rising elsewhere — you don't do it.** Don't over-claim it without a human-verification model.
- **Unquantified accuracy** is a credibility gap vs incumbents with thousands of logos — until §4.4 #2 is done.
- **The frontier is moving to edge VLMs** (Ambient Pulsar, NVIDIA's VLM blueprints). A fixed YOLO+rules pipeline risks looking dated in 1–2 years — plan a VLM reasoning layer for ambiguous events.
- **Scale/throughput is unproven** at 300 cameras on CPU — your own open question. Run `gpu_benchmark.py` to settle decode-bound vs inference-bound; it decides whether a heavier model is nearly free or costs camera-per-core budget, and whether cross-camera batching (lever ⑤) is worth building.
- **Channel.** Indian security sales run through SIs and OEMs (CP PLUS+Qualcomm edge alliance, Milestone/Genetec). Without an ONVIF/VMS-integration story you stay a point solution.

---

## 5. Module-by-module improvement map (grounded in the code)

Architecture note the inventory surfaced: **the live production path is `backend/server.py` → `live_analytics.start()` → `_LiveWorker` threads, which import the pipeline functions (`_create_camera_runtime`, `_process_camera_frame`) out of `app.py`.** `app.py`'s `main()` is a standalone cv2 app; `web_server.py` and `backend_runner.py`'s pool engine are dead/disabled. **[Likely — `backend/server.py` was not deep-read.]**

Findings I **personally confirmed in code** are tagged ✓. The rest come from the inventory pass and are worth a quick verify before acting.

### Detection & tracking
- **`detector.py`** ✓ — `conf > 0.45` hardcoded in two places; move to `inference_config`. `TARGET_CLASSES` includes cars/buses/trucks — wasted compute for a person-safety product unless something consumes vehicle tracks. `detect()`/`detect_batch()` are near-duplicate bodies that can drift.
- **`tracker.py`** ✓ — **`print()`s a multi-line block every frame, per track.** At 300 cameras this is a serious continuous I/O/CPU drain and log flood. Gate behind a debug flag. Also `lost_track_buffer=150` is FPS-dependent (~50s at your ~3fps) — make it config-driven.
- **`camera_registry.py`** — `transit_seconds()` (called per-candidate in the hot Re-ID loop) re-reads and re-parses `cameras.json` from disk *thousands of times/sec*. Add an mtime cache + a `frozenset`-keyed edge dict. **Big easy throughput win.**
- **`motion_gate.py`** — matches any `"motion"` topic, not the "started" edge → a camera emitting periodic "ongoing" events stays hot forever. No reconnect/backoff (fail-safe to full-rate, so safe, but saving is lost). Unvalidated against real ONVIF hardware (a CLAUDE.md blocker).

### Re-ID
- **`reid.py`** ✓ (partially) — `_log_match_attempt` prints 6 lines *per candidate per person per frame* — O(people×identities) prints/frame, the biggest avoidable Re-ID cost. The strong gate `STRONG_REID_THRESHOLD=0.80` is a hardcoded literal duplicating `inference_config`'s value, and the *same* 0.80 is applied to 84-dim colour/edge histograms in deferred mode where cosine 0.80 means something completely different — thresholds should switch on `embedder.deferred`.
- **`reid_search.py`** — `search()` re-reads and re-embeds *every* crop in `reid_crops/` on every call (no cache/index) — persist embeddings as `.npy`. Also mutates global `os.environ["REID_DEFERRED"]` + `inference_config.reload()` as a side effect — a concurrency hazard; pass a non-deferred constructor arg instead.

### Behaviour / safety
- **`fall_detector.py`** ✓ — well-engineered, but two real gaps: (1) the bbox aspect-ratio gate **misses falls toward/away from the camera** (bbox never goes horizontal), and pose-verify can't rescue it because pose only runs *after* a bbox-detected fall — add a vertical-extent-velocity second trigger; (2) `WINDOW_SIZE=8` is frame-count, so an 8-frame window is 2.7–8s depending on the adaptive gate rate — make it time-based like the cooldown already is. Also the global per-identity dicts grow with track-ID churn (prune on track loss).
- **`running.py`** — opens a fresh DB connection + commits *per event*; batch through `event.py`'s write buffer. Frame-count "sustained" logic under-detects at the idle rate.
- **`anomaly_detector.py`** — `_maybe_pose_augment` is a **stub**: it calls `pose_verify.verify_fall` (which returns no keypoints) and never computes raised-arms. Either wire a real `verify_raised_arms` or remove the dead augment so you're not implying a signal that isn't there. O(n²) all-pairs loop with globals pruned only on reset.
- **`pose_verify.py`** — `verify_fall` computes keypoints then throws them away (that's why anomaly can't do raised-arms) — add a `verify_pose()` returning keypoints so both callers share one inference. Torso-only logic returns 0 confidence when the torso is occluded — fall back to nose–ankle span.

### Zones / counting
- **`zone_logic.py`** ✓ — **dead code.** Uses `(x,y,w,h)` rect containment with an unreset global `track_history`; superseded by `event._point_inside_zone` (polygon) + `sv.PolygonZone`. No live importers. (My earlier "likely bug" was really "dead module" — delete or mark legacy.)
- **`zone_manager.py`** — `max_occupancy` silently defaults to 3 inside `build_pixel_zones`, contradicting "zones without a value are silent" — default to `None` and skip the check.
- **`line_counter.py`** — `_last_side` grows unbounded (prune on track loss); add a dead-band so a person loitering on the line doesn't rack up crossings.
- **`heatmap.py`** — uses raw `sqlite3` + `?` placeholders, **will crash on the Postgres path** every other module supports; route through `db_schema.connect_db`.

### Events / alerts / incidents
- **`event.py`** — module-level `DB_PATH = get_db_path()` captured at import binds stale if `SENTINEL_DB_PATH` is set later; resolve on use. `check_dress_code` runs per person per frame — verify it's cooled (classic false-positive firehose).
- **`alerts.py`** — `record_alert` does snapshot write + DB insert + callbacks **synchronously in the analytics thread** — an alert storm stalls the pipeline and can delay the next fall detection. Move snapshot encode off-thread. Add a defensive per-(camera,gid,type) debounce.
- **`incident_manager.py`** — uses wall-clock `time.time()`/`tm_hour` for the "night activity" bonus and decay **even on recorded footage**, ignoring the `video_time` it's handed — risk scores are wrong for any forensic/replay run.
- **`event_graph.py`** — rebuilt from a full table scan on every instantiation; add a time-bounded `_build(since=…)` before this bites at 300 cameras × months.
- **`alert_clip_recorder.py`** — records only *forward* from the alert, so clips never contain the lead-up to a fall/fight (the forensically critical seconds). Keep a short rolling JPEG ring buffer and prepend it.

### Search & NLP / AI
- **`query_engine.py`** — camera filter uses `cameras LIKE '%id%'` → `%1%` matches 1/10/11/21… a **substring false-match bug** for multi-camera rows. Also runs schema `ALTER`s on every query (migration-on-read) — move to startup.
- **`intent_manager.py` / `llm_parser.py`** — LLM output merged with no schema validation (a hallucinated key flows into filters); `json.loads` on raw model text with no `response_format` and no timeout/retry. Validate against known filter keys; add a timeout.
- **`summary_manager.py`** (uncommitted) — `_is_recent` compares `datetime.now()` (local) against UTC-written timestamps (tz skew at the window edge); and it pulls the 50 newest alerts then filters by camera in Python, so a busy multi-camera DB can report "secure" for a camera whose alerts fell outside the global top-50. Filter by camera in the query.
- **`periodic_report.py`** — likely connection-scope bug: `cur.execute`s appear to run *after* the `with connect_db() as conn:` block exits. `peak_simultaneous_people` scans all history ignoring the requested period. **[Likely — flagged by the inventory pass, not independently confirmed.]**

### Orchestration & serving
- **`live_analytics.py`** ✓ — **the missed-fall reset bug (§0).** Also: `_get_models` shares one detector/identity manager across workers, good; but the per-worker resets undo that safely-shared state. Cross-camera batching (`BatchInferenceManager`) adds latency with no throughput win on CPU — gate it on `torch.cuda.is_available()`. Split-decode opens a second full-res capture per camera — document the decoder-count cost.
- **`app.py`** — **extract `_process_camera_frame`/`_create_camera_runtime`/`CameraRuntime` into a `pipeline.py`** so `live_analytics` stops importing the whole cv2-GUI/`input()` module just to get two functions. The static-scene skip (`non_zero_ratio < 0.003`) means a motionless fallen person could be skipped on the headless path — force a periodic full scan.
- **Dead/duplicate:** `web_server.py` (dead stub, delete), `backend_runner.py` (~75% dead fork-engine — split out the live-used `latest_frames`/`FrameInjector` so nobody re-enables the crash-looper), `db.py` (largely stale single-camera schema), `mode_manager.py` vs `periodic_report.py` (two summary implementations that can disagree), `feature_test_driver.py` vs `_v2.py` (v2 is current).

### Config & infra
- **`inference_config.py`** ✓ — exemplary centralization. Two gaps: the 0.80 strong threshold is duplicated in `reid.py` (close it so config is truly the single source), and hot-`reload()` has a brief inconsistent window if a worker reads config concurrently.
- **`license_validator.py`** — the embedded public key is a *dev* key per the comment; add a loud startup assert if running non-eval with the dev key so nobody ships it. MAC fingerprinting is spoofable / breaks on NIC swap — document re-issue.
- **`db_schema.py`** — confirm WAL mode on the SQLite path (multi-camera threads rely on the global write lock); ensure all `LockedConnection` call sites use `with`.

### Benchmark / quantization
- All solid, but several seed random-noise or blank frames → YOLO finds nothing → Re-ID/batch cost is under-measured and wins are overstated. Require a real-frames dir. `gpu_benchmark.py` is the key blocker tool — add an explicit decode-only timing line so decode-vs-inference is unambiguous.

---

## 6. Prioritized roadmap

**Tier 0 — safety, do now**
1. Fix the per-worker safety-state reset in `live_analytics.py` (§0). Confirmed missed-fall bug.

**Tier 1 — cheap, high-impact, this week (no model change)**
2. Kill the per-frame `print`s in `tracker.py` and `reid.py` (hot-path CPU + log flood).
3. mtime-cache `camera_registry.cameras.json` reads (hot Re-ID loop).
4. Per-camera confidence/NMS tuning from a PR curve on your footage (§2.2) + temporal debounce/hysteresis on alerts (§3).
5. Fix `query_engine` `LIKE '%id%'` substring bug; port `heatmap.py` to `db_schema`.

**Tier 2 — the strategic decisions**
6. **Decide Path A vs B on licensing** (§1.2) — gates all model work. Recommendation: Path B.
7. Run `gpu_benchmark.py` → decode-bound vs inference-bound → decides model-upgrade economics and whether lever ⑤ is worth building.
8. Start **labelling your own camera footage** (§2.1) — the biggest accuracy lever and the input to Beta→Production proof. This is the one thing only you can do.

**Tier 3 — model migration (Path B) + accuracy**
9. Benchmark RTMDet-tiny & YOLOX-s on your CPU; swap the detector; re-validate behaviours.
10. Swap pose to RTMPose/MoveNet; re-validate on fall footage.
11. Add spatio-temporal gating + camera-aware re-ranking to the deferred Re-ID path (§2.4) — high value, near-zero live cost.
12. ByteTrack → BoT-SORT (GMC on, ReID off).

**Tier 4 — positioning & product**
13. Publish a measured accuracy number (§4.4 #2) — a market differentiator.
14. DPDP-compliant on-prem/retention story; ONVIF/VMS-integration story for the SI channel.
15. Plan a VLM reasoning layer for ambiguous events (hedge against the frontier shift).

---

## 7. Sources & caveats
- Model numbers are vendor/paper-reported (Ultralytics ONNX CPU figures; MOT17 HOTA; MSMT17 mAP) and must be re-measured on your 8-core box under ONNX/OpenVINO before capacity planning. GPU (T4 TensorRT) latencies are **not** CPU numbers.
- License claims verified upstream where marked ✓ in §1.1; others (RF-DETR/YOLOX/D-FINE Apache-2.0) are strongly supported but partly secondary-sourced — **open each repo's LICENSE and get counsel before shipping.** Weight licenses (CLIP-ReID/SOLIDER/MediaPipe bundle/ViTPose) may differ from code licenses.
- Competitor capability/accuracy/funding figures are self-reported and conflict across aggregators; small Indian school vendors have marketing-page evidence only — verify scale before treating as competitors. Two sources (`inc42.com` India market feature, `docs.ultralytics.com` exact CPU tables) were outside this environment's network allowlist.
- Module findings tagged ✓ were read directly; the rest come from a one-pass inventory and deserve a quick verify before action. `backend/server.py` (the real server) was not deep-read.
