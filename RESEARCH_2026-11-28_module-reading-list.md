# Module Reading List — Study Each Part of the Pipeline

**Date:** 2026-11-28 · **Purpose:** a per-module self-study guide. For every module: what it does, the concepts to learn to go deep, and canonical resources (official docs, key papers, reference repos). Use this to research each part on your own.

> Links are canonical/stable where possible. Papers are on arXiv; docs are official. Always prefer the official docs over a blog for API detail.

---

## 1. Detection & Tracking

### `detector.py` — object detection wrapper (YOLO / RT-DETR)
**Learn:** how single-stage detectors work (anchor-free heads, NMS, confidence vs IoU thresholds), the COCO class taxonomy, and ONNX/OpenVINO runtime execution providers.
- Ultralytics YOLO docs: https://docs.ultralytics.com/
- YOLOv8/YOLO11/YOLO26 model pages: https://docs.ultralytics.com/models/
- RT-DETR (DETRs Beat YOLOs): https://arxiv.org/abs/2304.08069
- ONNX Runtime execution providers: https://onnxruntime.ai/docs/execution-providers/
- OpenVINO toolkit (Intel CPU/NPU acceleration): https://docs.openvino.ai/
- NMS explained: https://learnopencv.com/non-maximum-suppression-theory-and-implementation-in-pytorch/

### `tracker.py` — multi-object tracking (ByteTrack)
**Learn:** tracking-by-detection, Kalman filters, the Hungarian/IoU association step, HOTA/MOTA metrics, and camera-motion compensation.
- ByteTrack paper: https://arxiv.org/abs/2110.06864
- supervision (your tracker lib) docs: https://supervision.roboflow.com/latest/trackers/
- BoT-SORT (camera-motion compensation): https://arxiv.org/abs/2206.14651
- OC-SORT: https://arxiv.org/abs/2203.14360
- HOTA metric: https://arxiv.org/abs/2009.07736
- MOT benchmark: https://motchallenge.net/

### `camera_stream.py` — RTSP capture + MJPEG streaming
**Learn:** RTSP/RTP transport, H.264/H.265 decoding, OpenCV `VideoCapture` quirks, FFmpeg capture options, and MJPEG-over-HTTP streaming.
- OpenCV VideoCapture: https://docs.opencv.org/4.x/d8/dfe/classcv_1_1VideoCapture.html
- FFmpeg RTSP/protocols: https://ffmpeg.org/ffmpeg-protocols.html#rtsp
- Hardware-accelerated decode in OpenCV: https://docs.opencv.org/4.x/d0/dff/tutorial_how_to_use_OpenCV_cap_for_video_capture.html
- FastAPI StreamingResponse: https://fastapi.tiangolo.com/advanced/custom-response/#streamingresponse

### `camera_registry.py` — camera topology & transit-time gating
**Learn:** camera-network topology for Re-ID, spatio-temporal constraints, graph modelling of a site.
- Spatio-temporal person Re-ID (travel-time priors): https://arxiv.org/abs/2111.09056
- Cross-camera trajectory association: https://arxiv.org/abs/2204.12900
- (General) graph modelling with networkx: https://networkx.org/documentation/stable/

### `motion_gate.py` — ONVIF camera-side motion gating
**Learn:** the ONVIF spec, PullPoint event subscription, motion-event semantics (started vs ongoing vs stopped).
- ONVIF Core spec & profiles: https://www.onvif.org/profiles/
- ONVIF events / PullPoint: https://www.onvif.org/specs/core/ONVIF-Core-Specification.pdf
- python-onvif-zeep (the lib you use): https://github.com/FalkTannhaeuser/python-onvif-zeep

---

## 2. Re-ID (cross-camera identity)

### `reid.py` — embedder + global identity manager
**Learn:** person Re-ID fundamentals, metric learning / cosine similarity, the domain-gap problem for surveillance, re-ranking, and quantized embedding parity.
- OSNet (your backbone): https://arxiv.org/abs/1905.00953
- torchreid / deep-person-reid: https://github.com/KaiyangZhou/deep-person-reid
- Re-ID survey (Ye et al., "Deep Learning for Person Re-ID"): https://arxiv.org/abs/2001.04193
- k-reciprocal re-ranking: https://arxiv.org/abs/1701.08398
- Camera-aware re-ranking (CA-Jaccard): https://arxiv.org/abs/2311.10605
- CLIP-ReID (vision-language, domain gap): https://arxiv.org/abs/2211.13977
- SOLIDER (human-centric pretraining): https://arxiv.org/abs/2303.17602
- FastReID (commercial-safe toolbox): https://github.com/JDAI-CV/fast-reid
- MSMT17 benchmark (surveillance-realistic): https://www.pkuvmc.com/dataset.html

### `reid_search.py` — deferred on-demand retrieval
**Learn:** embedding indexing & approximate nearest neighbour search (so a search isn't a full re-inference).
- FAISS (vector index): https://github.com/facebookresearch/faiss
- FAISS wiki / guidelines: https://github.com/facebookresearch/faiss/wiki/Guidelines-to-choose-an-index

---

## 3. Behaviour / Safety

### `fall_detector.py` — fall detection
**Learn:** bbox-geometry vs pose-based vs learned fall detection, the standard datasets, and false-alarm reduction via temporal voting.
- Vision-based fall detection survey: https://arxiv.org/abs/1812.10982
- Pose-based fall detection (MoveNet-style): https://arxiv.org/abs/2401.01587
- UR Fall Detection Dataset: http://fenix.ur.edu.pl/~mkepski/ds/uf.html
- Le2i fall dataset (widely used benchmark)
- Temporal voting to cut false alarms: https://arxiv.org/abs/2503.19501

### `running.py` — running/sprint detection
**Learn:** velocity estimation from tracks, perspective/scale normalization, optical flow as an alternative signal.
- Optical flow (Farnebäck / OpenCV): https://docs.opencv.org/4.x/d4/dee/tutorial_optical_flow.html
- Speed estimation from tracking (supervision example): https://supervision.roboflow.com/latest/how_to/track_objects/

### `anomaly_detector.py` — altercation / violence heuristic
**Learn:** video anomaly detection, violence detection, and the datasets — so you know when a heuristic should become a learned model.
- Video anomaly detection survey: https://arxiv.org/abs/2004.05993
- RWF-2000 violence dataset: https://github.com/mchengny/RWF2000-Video-Database-for-Violence-Detection
- Hockey Fight / Movies Fight datasets (classic violence benchmarks)
- Real-world anomaly detection (UCF-Crime): https://arxiv.org/abs/1801.04264

### `pose_verify.py` — event-gated pose estimation
**Learn:** 2D human pose estimation, the COCO 17-keypoint format, and the commercial-safe model options.
- COCO keypoints format: https://cocodataset.org/#keypoints-2020
- RTMPose (Apache-2.0): https://arxiv.org/abs/2303.07399 · https://github.com/open-mmlab/mmpose
- MoveNet (Apache-2.0, light CPU): https://www.tensorflow.org/hub/tutorials/movenet
- MediaPipe Pose / BlazePose: https://ai.google.dev/edge/mediapipe/solutions/vision/pose_landmarker

---

## 4. Zones / Counting

### `zone_manager.py`, `zone_logic.py` — zone definitions & containment
**Learn:** point-in-polygon tests, normalized vs pixel coordinates, polygon geometry.
- Point-in-polygon (ray casting): https://en.wikipedia.org/wiki/Point_in_polygon
- Shapely (robust geometry ops): https://shapely.readthedocs.io/
- supervision PolygonZone: https://supervision.roboflow.com/latest/detection/tools/polygon_zone/

### `line_counter.py` — directional tripwire counting
**Learn:** line-crossing counting, signed-area side tests, debounce/hysteresis.
- supervision LineZone (in/out counting): https://supervision.roboflow.com/latest/detection/tools/line_zone/

### `heatmap.py` — movement heatmap
**Learn:** kernel density estimation, Gaussian blur accumulation, colormaps.
- OpenCV colormaps & blur: https://docs.opencv.org/4.x/d3/d50/group__imgproc__colormap.html
- supervision HeatMapAnnotator: https://supervision.roboflow.com/latest/detection/annotators/

---

## 5. Events / Alerts / Incidents

### `event.py` — zone-session event engine + persistence
**Learn:** finite-state machines (enter→stay→leave sessions), write buffering, SQLite transactions.
- SQLite transactions & WAL: https://www.sqlite.org/wal.html
- State-machine modelling: https://refactoring.guru/design-patterns/state

### `alerts.py` — alert pipeline + notifications + snapshots
**Learn:** event-driven callbacks, debounce windows, snapshot encoding, off-thread I/O.
- Debouncing/throttling concepts: https://css-tricks.com/debouncing-throttling-explained-examples/
- Python concurrent.futures (off-thread work): https://docs.python.org/3/library/concurrent.futures.html

### `incident_manager.py` — risk scoring
**Learn:** time-decay scoring, event-weighting, video-time vs wall-clock correctness.
- Exponential decay / half-life scoring: https://en.wikipedia.org/wiki/Exponential_decay (apply to risk accumulation)

### `event_graph.py` — graph analytics over events
**Learn:** graph data models, multi-hop queries, path finding.
- networkx tutorial: https://networkx.org/documentation/stable/tutorial.html
- MultiDiGraph: https://networkx.org/documentation/stable/reference/classes/multidigraph.html

### `alert_clip_recorder.py`, `clip_service.py` — clip capture & playback
**Learn:** video encoding (H.264), browser-safe containers, ring buffers for pre-roll, media fragment URIs.
- FFmpeg H.264 encoding guide: https://trac.ffmpeg.org/wiki/Encode/H.264
- imageio-ffmpeg: https://github.com/imageio/imageio-ffmpeg
- Media Fragments (`#t=`) seeking: https://www.w3.org/TR/media-frags/

### `audit_log.py` — append-only audit trail
**Learn:** audit-logging best practices, tamper-evidence, retention/rotation.
- OWASP logging cheat sheet: https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html

---

## 6. Search & NLP / AI

### `query_engine.py` — SQL builder over events
**Learn:** parameterized queries (SQL injection safety), indexing for time-range scans, substring vs set-membership matching.
- SQL injection prevention: https://cheatsheetseries.owasp.org/cheatsheets/SQL_Injection_Prevention_Cheat_Sheet.html
- SQLite query planning / indexes: https://www.sqlite.org/queryplanner.html

### `intent_manager.py`, `llm_parser.py` — NL → filter parsing
**Learn:** natural-language-to-structured-query, LLM structured output / JSON mode, function calling, schema validation of model output.
- Groq API docs: https://console.groq.com/docs
- Structured outputs / JSON mode (general pattern): https://platform.openai.com/docs/guides/structured-outputs
- Pydantic (validate LLM output against a schema): https://docs.pydantic.dev/latest/
- Text-to-SQL survey: https://arxiv.org/abs/2208.13629

### `summary_manager.py`, `periodic_report.py`, `mode_manager.py` — summaries & reports
**Learn:** LLM summarization with grounding, recency windows, timezone-correct aggregation.
- Prompting for faithful summarization (Anthropic docs): https://docs.claude.com/en/docs/build-with-claude/prompt-engineering/overview
- Python datetime & timezones (UTC discipline): https://docs.python.org/3/library/datetime.html

---

## 7. Orchestration & Serving

### `live_analytics.py`, `app.py` — the live engine + shared pipeline
**Learn:** threading vs multiprocessing in Python (the GIL), producer-consumer patterns, RTSP ingestion at scale, and the industry-standard GPU pipeline (DeepStream) for when you scale.
- Python threading & the GIL: https://docs.python.org/3/library/threading.html · https://realpython.com/python-gil/
- Producer-consumer with queues: https://docs.python.org/3/library/queue.html
- NVIDIA DeepStream (reference multi-stream pipeline): https://docs.nvidia.com/metropolis/deepstream/dev-guide/
- GStreamer basics (DeepStream is built on it): https://gstreamer.freedesktop.org/documentation/tutorials/

### `backend_runner.py` — (legacy) multiprocessing pool + shared frames
**Learn:** multiprocessing, shared state, fork vs spawn, why the pool engine was disabled.
- multiprocessing & start methods: https://docs.python.org/3/library/multiprocessing.html#contexts-and-start-methods

### `backend/server.py` — the real FastAPI app
**Learn:** FastAPI routing, background tasks, auth, serving a single-page app.
- FastAPI docs: https://fastapi.tiangolo.com/
- FastAPI background tasks: https://fastapi.tiangolo.com/tutorial/background-tasks/

---

## 8. Config & Infra

### `inference_config.py` — single source of truth
**Learn:** 12-factor configuration (env > file > default), feature flags, config hot-reload.
- 12-Factor config: https://12factor.net/config
- Feature-flag patterns: https://martinfowler.com/articles/feature-toggles.html

### `db_schema.py`, `db.py` — DB abstraction (SQLite/Postgres)
**Learn:** SQLite WAL mode & concurrency, Postgres with psycopg2, parameter-style portability.
- SQLite WAL: https://www.sqlite.org/wal.html
- psycopg2: https://www.psycopg.org/docs/
- DB-API parameter styles (`?` vs `%s`): https://peps.python.org/pep-0249/#paramstyle

### `license_validator.py`, `generate_key.py` — licensing & signing
**Learn:** Ed25519 digital signatures, hardware fingerprinting, software-licensing design.
- Ed25519: https://ed25519.cr.yp.to/
- `cryptography` library (what you use): https://cryptography.io/en/latest/
- Hardware-fingerprint tradeoffs (MAC spoofing, composite IDs): general reading on node-locked licensing.

### `school_calendar.py` — holiday/schedule registry
**Learn:** schedule-aware alerting (active hours, holidays) — generalizes to "business hours" per site (see the generic-platform doc).

---

## 9. Benchmark / Quantization Tooling

### `quantize.py`, `validate_quantization.py` — FP16/INT8 + parity gate
**Learn:** post-training quantization, calibration, TensorRT engines, and why a safety detector needs a recall-parity gate before INT8.
- NVIDIA TensorRT docs: https://docs.nvidia.com/deeplearning/tensorrt/
- ONNX Runtime quantization: https://onnxruntime.ai/docs/performance/model-optimizations/quantization.html
- Quantization survey (PTQ vs QAT): https://arxiv.org/abs/2103.13630
- Ultralytics export (TensorRT/ONNX/TFLite): https://docs.ultralytics.com/modes/export/

### `export_models.py` — ONNX / Edge-TPU / TFLite export
**Learn:** ONNX export, Edge-TPU (Coral) compilation, embedding-space parity across devices.
- ONNX format: https://onnx.ai/
- Coral Edge TPU compiler: https://coral.ai/docs/edgetpu/compiler/
- Hailo export path (edge accelerator): https://docs.ultralytics.com/integrations/hailo/

### `gpu_benchmark.py`, `benchmark_*.py` — throughput measurement
**Learn:** correct GPU timing (`torch.cuda.synchronize`), decode-bound vs inference-bound analysis, cameras-per-box capacity modelling.
- PyTorch benchmarking (CUDA sync, warmup): https://pytorch.org/tutorials/recipes/recipes/benchmark.html

---

## Cross-cutting foundations (worth a dedicated study block)
- **Computer-vision fundamentals:** https://szeliski.org/Book/ (Szeliski, free PDF)
- **Deep learning for CV (CS231n):** https://cs231n.github.io/
- **Metric learning / embeddings** (underpins Re-ID): https://arxiv.org/abs/1703.07737 (In Defense of the Triplet Loss)
- **Real-time video pipelines at scale:** NVIDIA Metropolis overview: https://developer.nvidia.com/metropolis
- **Evaluation discipline** (precision/recall, PR curves, calibration): https://scikit-learn.org/stable/modules/model_evaluation.html

> For the model-choice decisions themselves, see `RESEARCH_2026-11-28_model-comparison-paid-and-free.md`. For the multi-vertical product direction and standout features, see `RESEARCH_2026-11-28_generic-platform-and-features.md`.
