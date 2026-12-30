"""Person detection + tracking accuracy on MOT17 train (internal benchmarking only).

MOTChallenge data is CC BY-NC-SA 3.0: fine for internal measurement, do not publish
scores for a commercial product without permission.

    python -m evaluation.score_mot download --dest data/mot17
    python -m evaluation.score_mot score    --dest data/mot17 --stride 2 --out bench_out/mot17.json

Runs the SAME components and thresholds as the live pipeline: ``HumanDetector``
(yolov8n, conf > 0.45, person class only for scoring) -> ``PersonTracker``
(ByteTrack, activation 0.45, buffer 150), on every ``--stride``-th frame (live
uses 2). Only processed frames are scored.

GT follows the MOTChallenge protocol: class 1 (pedestrian) with consider-flag 1
are targets. Predictions overlapping (IoU >= 0.5) a distractor class (2 person on
vehicle, 7 static person, 8 distractor, 12 reflection) are removed before
matching, as the official devkit does. Metrics come from py-motmetrics
(IoU >= 0.5): MOTA, IDF1, ID switches, detection precision and recall. Numbers can differ
slightly from the official TrackEval, but they compare consistently across runs.

The public ``sequenceVideos/*-raw.webm`` files are 960x540 re-encodes (MOT17-05:
640x480). Boxes are scaled to the GT resolution from seqinfo.ini.
"""

import argparse
import configparser
import io
import json
import os
import sys
import time
import urllib.request
import zipfile

import numpy as np

SEQS = ["MOT17-02", "MOT17-04", "MOT17-05", "MOT17-09", "MOT17-10", "MOT17-11", "MOT17-13"]
BASE = "https://motchallenge.net/"
DISTRACTORS = {2, 7, 8, 12}


def download(dest: str) -> int:
    os.makedirs(os.path.join(dest, "videos"), exist_ok=True)
    if not os.path.isdir(os.path.join(dest, "labels", "train")):
        with urllib.request.urlopen(BASE + "data/MOT17Labels.zip", timeout=300) as r:
            zipfile.ZipFile(io.BytesIO(r.read())).extractall(os.path.join(dest, "labels"))
    for s in SEQS:
        path = os.path.join(dest, "videos", f"{s}.webm")
        if not os.path.exists(path):
            with urllib.request.urlopen(BASE + f"sequenceVideos/{s}-FRCNN-raw.webm", timeout=300) as r, \
                    open(path, "wb") as fh:
                fh.write(r.read())
        print("[mot17]", s)
    return 0


def _iou(a, b):
    ix1, iy1 = np.maximum(a[:, None, 0], b[None, :, 0]), np.maximum(a[:, None, 1], b[None, :, 1])
    ix2, iy2 = np.minimum(a[:, None, 2], b[None, :, 2]), np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.clip(ix2 - ix1, 0, None) * np.clip(iy2 - iy1, 0, None)
    area = lambda x: (x[:, 2] - x[:, 0]) * (x[:, 3] - x[:, 1])  # noqa: E731
    return inter / (area(a)[:, None] + area(b)[None, :] - inter + 1e-9)


def _load_gt(seq_dir: str):
    gt = {}
    for row in np.loadtxt(os.path.join(seq_dir, "gt", "gt.txt"), delimiter=","):
        f, tid, x, y, w, h, flag, cls = int(row[0]), int(row[1]), *row[2:6], int(row[6]), int(row[7])
        kind = "target" if (cls == 1 and flag == 1) else ("distractor" if cls in DISTRACTORS else None)
        if kind:
            gt.setdefault(f, []).append((kind, tid, x, y, x + w, y + h))
    return gt


def score_sequence(dest, seq, stride, detector, tracker_cls, mm):
    seq_dir = os.path.join(dest, "labels", "train", f"{seq}-FRCNN")
    ini = configparser.ConfigParser()
    ini.read(os.path.join(seq_dir, "seqinfo.ini"))
    gt_w = int(ini["Sequence"]["imWidth"])
    gt = _load_gt(seq_dir)

    import cv2
    cap = cv2.VideoCapture(os.path.join(dest, "videos", f"{seq}.webm"))
    scale = gt_w / float(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    tracker = tracker_cls()
    acc = mm.MOTAccumulator(auto_id=True)
    frame_no, det_ms, trk_ms = 0, [], []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frame_no += 1  # MOT frames are 1-based
        if (frame_no - 1) % stride:
            continue
        t0 = time.perf_counter()
        dets = detector.detect(frame)
        t1 = time.perf_counter()
        tracks = tracker.update(frame, dets)
        t2 = time.perf_counter()
        det_ms.append((t1 - t0) * 1000)
        trk_ms.append((t2 - t1) * 1000)

        pred = np.array([[x1 * scale, y1 * scale, x2 * scale, y2 * scale, tid]
                         for x1, y1, x2, y2, tid, cls in tracks if cls == 0], dtype=float).reshape(-1, 5)
        rows = gt.get(frame_no, [])
        tgt = np.array([r[2:] for r in rows if r[0] == "target"], dtype=float).reshape(-1, 4)
        tgt_ids = [r[1] for r in rows if r[0] == "target"]
        dis = np.array([r[2:] for r in rows if r[0] == "distractor"], dtype=float).reshape(-1, 4)
        if len(pred) and len(dis):
            # Drop predictions that sit on a distractor (and not better on a target).
            iou_d = _iou(pred[:, :4], dis).max(axis=1)
            iou_t = _iou(pred[:, :4], tgt).max(axis=1) if len(tgt) else np.zeros(len(pred))
            pred = pred[~((iou_d >= 0.5) & (iou_d > iou_t))]
        # motmetrics' iou_matrix uses np.asfarray (gone in NumPy 2), so build it here.
        if len(tgt) and len(pred):
            iou = _iou(tgt[:, :4], pred[:, :4])
            dist = np.where(iou >= 0.5, 1.0 - iou, np.nan)
        else:
            dist = np.empty((len(tgt), len(pred)))
        acc.update(tgt_ids, [int(p[4]) for p in pred], dist)
    cap.release()
    return acc, {"frames_scored": len(det_ms), "detect_ms_median": round(float(np.median(det_ms)), 1),
                 "track_ms_median": round(float(np.median(trk_ms)), 2)}


def score(dest, stride, out, weights, seqs=None):
    import contextlib

    import motmetrics as mm
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from detector import HumanDetector
    from tracker import PersonTracker

    detector = HumanDetector(model_type="yolo", weights=weights)
    accs, names, timing = [], [], {}
    for seq in (seqs or SEQS):
        with contextlib.redirect_stdout(io.StringIO()):  # PersonTracker prints per frame
            acc, t = score_sequence(dest, seq, stride, detector, PersonTracker, mm)
        accs.append(acc)
        names.append(seq)
        timing[seq] = t
        print(f"[mot17] {seq} scored {t}", flush=True)
    mh = mm.metrics.create()
    metrics = ["mota", "idf1", "precision", "recall", "num_switches", "num_false_positives",
               "num_misses", "num_objects", "mostly_tracked", "mostly_lost", "num_unique_objects"]
    summary = mh.compute_many(accs, metrics=metrics, names=names, generate_overall=True)
    print(mm.io.render_summary(summary, formatters=mh.formatters,
                               namemap=mm.io.motchallenge_metric_names))
    import inference_config
    report = {"stride": stride, "weights": weights, "detector_conf": inference_config.detector_conf(),
              "detector_imgsz": inference_config.detector_imgsz(),
              "per_sequence": json.loads(summary.to_json(orient="index")), "timing": timing}
    if out:
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "w") as fh:
            json.dump(report, fh, indent=1)
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["download", "score"])
    ap.add_argument("--dest", default="data/mot17")
    ap.add_argument("--stride", type=int, default=2, help="process every Nth frame (live pipeline: 2)")
    ap.add_argument("--weights", default="yolov8n.pt")
    ap.add_argument("--out", default=None)
    ap.add_argument("--seqs", default="", help="comma list, e.g. MOT17-02,MOT17-09 (default: all 7)")
    a = ap.parse_args(argv)
    if a.cmd == "download":
        return download(a.dest)
    score(a.dest, a.stride, a.out, a.weights, [x for x in a.seqs.split(',') if x] or None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
