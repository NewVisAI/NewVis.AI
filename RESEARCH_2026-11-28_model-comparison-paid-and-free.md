# Model Comparison — Paid & Free, Best-in-Class vs Commercial-Safe

**Date:** 2026-11-28 · **Purpose:** compare models across every pipeline stage **including paid/licensed and cloud options**, and recommend by tier so you can offer customers the best available at each price point.

**Framing:** two axes per stage — **(1) best accuracy/capability regardless of cost or license**, and **(2) best commercial-safe (Apache/MIT, $0, no copyleft)**. A tiered product can use the paid best for a premium offering and the commercial-safe pick for the base offering.

> Numbers are vendor/author-reported and conflict across sources; **re-measure on your own hardware and footage before committing.** GPU latencies (T4 TensorRT) are NOT CPU numbers. License claims need counsel + each repo's LICENSE before shipping.

---

## 0. TL;DR recommendation matrix

| Stage | Premium tier (paid/license OK) | Commercial-safe base (free) | Your current |
|---|---|---|---|
| **Detection (person-first)** | **NVIDIA TAO PeopleNet / PeopleNet-Transformer** (purpose-built person+bag+face) or **Ultralytics YOLO26** (Enterprise license) | **RTMDet-tiny** or **YOLOX-s** (Apache-2.0); **RT-DETRv2** on GPU | YOLOv8n (AGPL — blocked commercially) |
| **Detection (max accuracy, GPU)** | **RF-DETR-L/2XL** or **D-FINE-X** | **RF-DETR / D-FINE** (Apache-2.0) — same models, free | — |
| **Pose (fall verify)** | RTMPose-L / ViTPose (GPU) | **RTMPose** or **MoveNet** (Apache-2.0) | yolov8n-pose (AGPL — blocked) |
| **Tracking** | BoT-SORT / Deep OC-SORT | **BoT-SORT (GMC)** (MIT) | ByteTrack (MIT — fine) |
| **Re-ID** | CLIP-ReID / SOLIDER (offline, GPU) | **OSNet** (keep) / **FastReID** (Apache-2.0) | OSNet (MIT — fine) |
| **Fully-managed option** | **AWS Rekognition** / Azure / Google (cloud, per-minute) | n/a (self-host is the free path) | — |
| **Edge deployment** | **Hailo-8/10** accelerator + any of the above | CPU ONNX/OpenVINO | CPU ONNX |

**Headline:** For a *security* product, **NVIDIA TAO PeopleNet is the most interesting paid option you're not using** — it's purpose-built for person/bag/face in surveillance (not general COCO), commercially licensable, and TensorRT-optimized for the GPU/edge box. For max COCO accuracy, **RF-DETR and D-FINE lead and are Apache-2.0 (free)**. For commercial-safe CPU now, **RTMDet-tiny / YOLOX-s**.

---

## 1. DETECTION

### 1a. Purpose-built security models (paid/licensed) — the differentiator
- **NVIDIA TAO PeopleNet** — detects **person, bag, face**; trained on large proprietary surveillance data (not COCO), so it generalizes to CCTV angles better out-of-the-box than a COCO YOLO. Variants: ResNet-based (pruned/unpruned/INT8) and **PeopleNet-Transformer** (higher accuracy). **License:** NGC model card says "ready for commercial use," but forum guidance says the safe commercial route is to **fine-tune it as pretrained weights** rather than redistribute the raw weights, and unencrypted weights may need **NVIDIA AI Enterprise**. **Verify the EULA.** Runs best on NVIDIA (DeepStream/TensorRT) — i.e. your future GPU box, or a Jetson/edge.
  - PeopleNet: https://catalog.ngc.nvidia.com/orgs/nvidia/teams/tao/models/peoplenet
  - PeopleNet-Transformer: https://catalog.ngc.nvidia.com/orgs/nvidia/teams/tao/models/peoplenet_transformer
- **Ultralytics YOLO26 / YOLO11 (Enterprise license)** — best low-latency CPU detector on paper (YOLO26n ~40.9 mAP, ~39ms CPU ONNX, optional NMS-free head). AGPL unless you buy Enterprise. **Price:** no public list; billing docs say "custom quote"; informal third-party estimates ~$5k–$20k/yr by company size (**unverified, treat as rough**).

### 1b. Max-accuracy detectors (Apache-2.0 — free AND best-in-class)
These are the rare case where the best accuracy is *also* commercial-safe — but they're GPU-class (your RTX phase, not 300-cam CPU):
- **RF-DETR** (Roboflow, Apache-2.0, ICLR 2026) — SOTA COCO; reported RF-DETR-M 54.8 AP, L ~60.1 AP, 2XL ~60.5 AP @ 6.8ms T4. Nano/Small exist for lighter use. **Avoid Atto/Femto/Pico/XL/2XL if they carry the restrictive "Platform" license — confirm per-variant.** https://github.com/roboflow/rf-detr
- **D-FINE** (Apache-2.0) — high accuracy (D-FINE-X ~59.3 AP); strong fine-tuning results. Speed figures conflict by source. https://arxiv.org/abs/2410.13842
- **RT-DETRv2 / v3** (Apache-2.0, original lyuwenyu repo — NOT the Ultralytics port, which is AGPL) — stable transformer baseline, ~54 AP (R50). https://github.com/lyuwenyu/RT-DETR

### 1c. Commercial-safe CPU detectors (for the 300-camera base tier)
- **RTMDet-tiny** (OpenMMLab, Apache-2.0) — best permissive accuracy at nano scale (~41 mAP, ~4.8M params), efficiency-designed. **CPU latency on your 8-core box is the open question — benchmark it.** https://github.com/open-mmlab/mmdetection
- **YOLOX-s / -tiny** (Megvii, Apache-2.0) — older (2021) but proven CPU-deployable, mature ONNX/OpenVINO tooling, no surprises. Safe fallback if RTMDet-tiny is too slow. https://github.com/Megvii-BaseDetection/YOLOX

### 1d. Avoid (license)
- **BLOCKED copyleft:** YOLOv8/v10/v11/v12/YOLO26 (AGPL-3.0, unless Enterprise), YOLOv7/v9 (GPL-3.0).
- **BLOCKED weights:** YOLO-NAS (weights non-commercial + project unmaintained).

### 1e. Detection decision guide
- **Base tier, CPU, commercial-safe:** RTMDet-tiny → benchmark → fall back to YOLOX-s.
- **Premium tier, GPU:** RF-DETR or D-FINE (free, best accuracy) **or** PeopleNet (purpose-built for security; needs NVIDIA stack + EULA check).
- **Fastest path if you want to keep Ultralytics tooling:** buy Enterprise, use YOLO26 — but you pay recurring and inherit the "archive on non-renewal" clause. Not recommended for an early startup unless CPU benchmarks prove the permissive options can't hit latency.
- **Whichever you pick: fine-tune on your own footage** — bigger accuracy gain than the architecture choice (see the accuracy section of `RESEARCH_2026-11-28_models-accuracy-competitors-modules.md`).

---

## 2. POSE (fall verification)
Current `yolov8n-pose` is AGPL — swap it. Permissive options are strong:
- **RTMPose** (Apache-2.0) — real-time, CPU-capable, SOTA-class; pairs with RTMDet for one Apache-2.0 toolchain. **Top pick.** https://github.com/open-mmlab/mmpose
- **MoveNet-Thunder/Lightning** (Apache-2.0) — lightest standalone CPU option, ~30 FPS. https://www.tensorflow.org/hub/tutorials/movenet
- **MediaPipe Pose / BlazePose** (Apache-2.0 code; confirm model-bundle terms) — easy integration. https://ai.google.dev/edge/mediapipe/solutions/vision/pose_landmarker
- **ViTPose** (higher accuracy, GPU-leaning; check weight terms) — premium tier.
- **Avoid:** OpenPose (non-commercial).

---

## 3. TRACKING
All cluster at 63–65 HOTA on MOT17 — choose on robustness source + license, not raw accuracy:
- **BoT-SORT** (MIT) — camera-motion compensation (GMC); best for PTZ/wobble. **Recommended upgrade from ByteTrack, run ReID-off on CPU.** https://github.com/NirAharon/BoT-SORT
- **OC-SORT** (MIT) — occlusion/non-linear motion, no ReID cost. https://github.com/noahcao/OC_SORT
- **Deep OC-SORT** (MIT) — adaptive ReID, higher cost, premium/GPU. https://github.com/GerardMaggiolino/Deep-OC-SORT
- **ByteTrack** (MIT) — your current baseline, cheapest.
- **Avoid (license):** StrongSORT / SORT / DeepSORT (GPL-3.0).

---

## 4. RE-ID
- **Keep OSNet** (MIT) for live — light, CPU-friendly, already clean. The gains are in post-processing (k-reciprocal + camera-aware re-ranking + spatio-temporal gating), not the backbone.
- **FastReID** (Apache-2.0) — commercial-safe upgrade toolbox if you want a stronger backbone. https://github.com/JDAI-CV/fast-reid
- **CLIP-ReID / SOLIDER** — best accuracy and best at the surveillance domain gap (uniforms, occlusion), but heavier → run as an **offline/deferred matcher on the GPU box**. **Verify weight licenses** (code may be permissive while weights carry dataset terms).

---

## 5. Fully-managed cloud APIs (a different build-vs-buy axis)
If a customer wants zero on-prem ML, or you want a fast premium option, managed APIs trade recurring per-minute cost for zero model ops — but they conflict with your **privacy-local** differentiator and send footage to the cloud (a DPDP/GDPR consideration for schools/offices). Use for specific premium features, not the core.

| Service | Person/video strength | Rough pricing (verify on official calculators) | Notes |
|---|---|---|---|
| **AWS Rekognition** | Most mature for live + stored person tracking (Kinesis Video Streams, person pathing, PPE detection, face search) | Stored video ~$0.10/min; streaming person/pet/package ~$0.008/min (sources conflict — one says $0.12/min); images ~$0.001 each | Best of the three for person-focused video |
| **Google Cloud Video Intelligence / Vertex AI Vision** | Good general video analysis; **face recognition prohibited** | Video label ~$0.10/min; Vertex AI Vision streams ~$0.30/h (one source) or ~$10/stream/mo (another) | Pricing varies by feature |
| **Azure AI Vision / Video Indexer** | Spatial Analysis covers workplace/retail; less direct live person tracking | Video Indexer ~$0.045–$0.15/min by preset; 5,000 free transactions/mo | Best if customer is Microsoft-stack |

**Verdict:** managed APIs are a *premium add-on or prototyping shortcut*, not your base — the per-minute cost at 300 cameras is punishing and it breaks privacy-local. Keep self-hosted as the core.

---

## 6. Edge-accelerator deployment (orthogonal to model choice)
When CPU isn't enough and you don't want a full GPU, an edge accelerator runs your chosen model cheaply:
- **Hailo-8 / Hailo-10H** — Model Zoo includes YOLOv5/v8/YOLOX/DAMO-YOLO; Ultralytics documents a Hailo export path (YOLOv8/YOLO11/YOLO26). Third-party report: YOLOv11n ~28 FPS on Hailo-8 + RK3576. In production in self-checkout kiosks and bag-screening (Dec 2025). **Verify commercial licensing/pricing separately.** https://hailo.ai/ · https://docs.ultralytics.com/integrations/hailo/
- **Google Coral Edge TPU** — your code already supports an `_edgetpu.tflite` path; needs INT8 + the edgetpu-compiler. https://coral.ai/
- **NVIDIA Jetson Orin** — the natural home for PeopleNet/DeepStream at the edge.

**Capacity note:** your pending `gpu_benchmark.py` (decode-bound vs inference-bound) decides whether an accelerator even helps — if you're decode-bound, offload decode (hardware decode / sub-stream) before spending on an inference accelerator.

---

## 7. How to choose, concretely
1. **Decide the base-tier license stance** (commercial-safe vs pay for Ultralytics). For a startup: commercial-safe base (RTMDet-tiny/YOLOX-s + RTMPose + BoT-SORT + OSNet), all $0.
2. **Benchmark** RTMDet-tiny and YOLOX-s on your 8-core CPU (ONNX + OpenVINO) — this is the gating measurement.
3. **For the premium/GPU tier**, evaluate **RF-DETR/D-FINE (free, best COCO accuracy)** vs **PeopleNet (purpose-built security, needs NVIDIA stack + EULA)**. PeopleNet is worth a serious look precisely because it's trained for surveillance, not COCO.
4. **Re-ID/tracking need no paid model** — you're already clean; invest in post-processing instead.
5. **Offer managed cloud (Rekognition) only as a premium add-on** for customers who accept cloud and want zero ops.
6. **Fine-tune whatever you choose on your own footage** — the single biggest accuracy lever, and it recovers any gap from choosing a permissive base over the AGPL best.

---

## Sources
- Ultralytics licensing/pricing: [billing docs](https://docs.ultralytics.com/platform/account/billing) · [YOLO licenses explained](https://www.libreyolo.com/articles/yolo-licenses-explained) · [license page](https://www.ultralytics.com/license)
- NVIDIA TAO PeopleNet: [NGC PeopleNet](https://catalog.ngc.nvidia.com/orgs/nvidia/teams/tao/models/peoplenet) · [PeopleNet-Transformer](https://catalog.ngc.nvidia.com/orgs/nvidia/teams/tao/models/peoplenet_transformer) · [commercial-licensing forum thread](https://forums.developer.nvidia.com/t/understanding-tao-models-commercial-licensing/281977)
- Detector benchmarks: [RF-DETR repo](https://github.com/roboflow/rf-detr) · [RF-DETR vs alternatives](https://blog.roboflow.com/rf-detr-vs-alternatives/) · [YOLO26 analysis](https://arxiv.org/html/2601.12882) · [RT-DETR](https://arxiv.org/abs/2304.08069) · [D-FINE](https://arxiv.org/abs/2410.13842)
- Cloud APIs: [Rekognition vs Azure vs Google (2026)](https://triotechsystems.com/amazon-rekognition-vs-azure-ai-vision-vs-google-vision-ai/) · [Rekognition pricing](https://aws.amazon.com/rekognition/pricing/)
- Edge: [Hailo](https://hailo.ai/) · [Ultralytics Hailo export](https://docs.ultralytics.com/integrations/hailo/) · [Coral](https://coral.ai/)
- Re-ID/tracking repos & papers linked inline and in the module reading list.

> Every price and benchmark here is vendor/author-reported and should be re-verified on official pages and your own hardware before it informs a customer commitment.
