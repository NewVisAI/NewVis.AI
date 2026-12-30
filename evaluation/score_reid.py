"""Re-ID accuracy on MOT17 identities (internal benchmarking only; CC BY-NC-SA data).

There is no reachable cross-camera Re-ID dataset from this environment, so this measures
the identity function on MOT17's ground-truth identities, two ways:

  crops  Embedding quality only. Crops of every labelled person (visibility >= 0.6,
         height >= 96 px at GT resolution), sampled every 1 s, at most 12 per identity. Reports:
           - retrieval: rank-1 / mAP, with each identity's first crop as the query and
             every crop >= 2 s later as the gallery (all identities in the sequence,
             plus every other sequence's crops as distractors);
           - verification on the pairs GlobalIdentityManager actually compares (same
             sequence, 1 to 20 s apart): ROC-AUC, TPR at FPR 1 % / 5 %, and the threshold
             that gives FPR 1 %. Use that threshold to set REID_SIMILARITY_THRESHOLD.
  e2e    The production matcher. Detector -> ByteTrack -> GlobalIdentityManager, scored
         with motmetrics on the GLOBAL id instead of the track id. If Re-ID re-links
         people whose track broke, IDF1 goes up versus the tracker alone. If it merges
         different people, ID switches go up.

Same scene, same camera: this is easier than true cross-camera Re-ID (no viewpoint or
lighting change), so treat a pass here as necessary, not sufficient.

    python -m evaluation.score_reid crops --backends fallback,onnx --onnx models/osnet_x1_0_msmt17.onnx
    python -m evaluation.score_reid e2e   --backend onnx --onnx models/osnet_x1_0_msmt17.onnx --seqs MOT17-02,...
"""

import argparse
import configparser
import contextlib
import io
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evaluation.score_mot import SEQS, _iou, _load_gt  # noqa: E402

SAMPLE_S = 1.0
MAX_PER_ID = 12
MIN_H = 96
MIN_VIS = 0.6
GAP_S = 2.0
PAIR_MIN_S, PAIR_MAX_S = 1.0, 20.0


def _seq_info(dest, seq):
    seq_dir = os.path.join(dest, "labels", "train", f"{seq}-FRCNN")
    ini = configparser.ConfigParser()
    ini.read(os.path.join(seq_dir, "seqinfo.ini"))
    return seq_dir, int(ini["Sequence"]["imWidth"]), float(ini["Sequence"]["frameRate"])


def _set_backend(backend, onnx_path):
    """Point inference_config at the wanted Re-ID backend and build the production embedder."""
    import inference_config
    if backend == "onnx":
        os.environ["REID_MODEL_ONNX"] = onnx_path
    else:
        os.environ["REID_MODEL_ONNX"] = "/nonexistent.onnx"
    inference_config.reload()
    import reid
    if backend == "fallback":
        return None, reid
    with contextlib.redirect_stdout(io.StringIO()):
        emb = reid.NeuralReIDEmbedder()
    if emb.backend_name != backend:
        raise SystemExit(f"wanted Re-ID backend {backend!r}, got {emb.backend_name!r}")
    return emb, reid


def collect_crops(dest, seqs):
    """[(seq, gid, t, crop_bgr)] for visible, large-enough labelled people."""
    import cv2
    out = []
    for seq in seqs:
        seq_dir, gt_w, fps = _seq_info(dest, seq)
        rows = np.loadtxt(os.path.join(seq_dir, "gt", "gt.txt"), delimiter=",")
        step = max(1, int(round(SAMPLE_S * fps)))
        want, per_id = {}, {}
        for r in rows:
            f, tid, x, y, w, h, flag, cls, vis = int(r[0]), int(r[1]), *r[2:6], int(r[6]), int(r[7]), r[8]
            if cls == 1 and flag == 1 and vis >= MIN_VIS and h >= MIN_H and (f - 1) % step == 0:
                if per_id.get(tid, 0) < MAX_PER_ID:
                    per_id[tid] = per_id.get(tid, 0) + 1
                    want.setdefault(f, []).append((tid, x, y, w, h))
        cap = cv2.VideoCapture(os.path.join(dest, "videos", f"{seq}.webm"))
        sc = float(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) / gt_w
        f = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            f += 1
            for tid, x, y, w, h in want.get(f, []):
                x1, y1 = max(0, int(x * sc)), max(0, int(y * sc))
                x2, y2 = min(frame.shape[1], int((x + w) * sc)), min(frame.shape[0], int((y + h) * sc))
                if x2 - x1 >= 8 and y2 - y1 >= 16:
                    # keep only the crop (the embedders take frame + bbox; the crop is the frame)
                    crop = frame[y1:y2, x1:x2].copy()
                    out.append((seq, int(tid), (f - 1) / fps, crop, (0, 0, x2 - x1, y2 - y1)))
        cap.release()
        print(f"[reid] {seq}: {sum(1 for c in out if c[0] == seq)} crops", flush=True)
    return out


def _embed_all(crops, backend, onnx_path):
    emb, reid = _set_backend(backend, onnx_path)
    vecs, t0 = [], time.perf_counter()
    for _seq, _gid, _t, frame, bb in crops:
        if emb is None:
            v = reid._extract_fallback_embedding(frame, bb)
        else:
            v = emb.extract(frame, bb)
        vecs.append(np.asarray(v, dtype=np.float32))
    ms = (time.perf_counter() - t0) * 1000 / max(1, len(crops))
    X = np.stack(vecs)
    X /= np.linalg.norm(X, axis=1, keepdims=True) + 1e-12
    return X, ms


def _roc(pos, neg):
    s = np.concatenate([pos, neg])
    y = np.concatenate([np.ones(len(pos)), np.zeros(len(neg))])
    order = np.argsort(-s)
    s, y = s[order], y[order]
    tpr = np.cumsum(y) / max(1, y.sum())
    fpr = np.cumsum(1 - y) / max(1, (1 - y).sum())
    auc = float(np.trapezoid(tpr, fpr))

    def at(f):
        i = np.searchsorted(fpr, f, side="right") - 1
        i = max(i, 0)
        return float(tpr[i]), float(s[i])
    return auc, at(0.01), at(0.05)


def crops_report(crops, X):
    seq = np.array([c[0] for c in crops])
    gid = np.array([c[1] for c in crops])
    t = np.array([c[2] for c in crops])
    S = X @ X.T

    # Retrieval.
    r1, aps = [], []
    for s in np.unique(seq):
        for g in np.unique(gid[seq == s]):
            idx = np.where((seq == s) & (gid == g))[0]
            q = idx[np.argmin(t[idx])]
            gal = np.where(((seq == s) & (t >= t[q] + GAP_S)) | (seq != s))[0]
            match = (seq[gal] == s) & (gid[gal] == g)
            if not match.any():
                continue
            order = np.argsort(-S[q, gal])
            m = match[order]
            r1.append(bool(m[0]))
            hits = np.where(m)[0]
            aps.append(float(np.mean((np.arange(len(hits)) + 1) / (hits + 1))))

    # Verification on the pairs the live matcher compares.
    pos, neg = [], []
    for s in np.unique(seq):
        idx = np.where(seq == s)[0]
        dt = np.abs(t[idx][:, None] - t[idx][None, :])
        iu = np.triu_indices(len(idx), 1)
        sel = (dt[iu] >= PAIR_MIN_S) & (dt[iu] <= PAIR_MAX_S)
        a, b = idx[iu[0][sel]], idx[iu[1][sel]]
        same = gid[a] == gid[b]
        pos.append(S[a[same], b[same]])
        neg.append(S[a[~same], b[~same]])
    pos, neg = np.concatenate(pos), np.concatenate(neg)
    auc, (tpr1, thr1), (tpr5, thr5) = _roc(pos, neg)
    return {
        "queries": len(r1), "rank1": round(float(np.mean(r1)), 4), "mAP": round(float(np.mean(aps)), 4),
        "pairs_pos": int(len(pos)), "pairs_neg": int(len(neg)),
        "sim_same_median": round(float(np.median(pos)), 3), "sim_diff_median": round(float(np.median(neg)), 3),
        "sim_diff_p99": round(float(np.percentile(neg, 99)), 3),
        "roc_auc": round(auc, 4), "tpr_at_fpr1": round(tpr1, 4), "thr_at_fpr1": round(thr1, 3),
        "tpr_at_fpr5": round(tpr5, 4), "thr_at_fpr5": round(thr5, 3),
        # The live rule's fixed cut-offs, for reference.
        "fpr_at_0.80": round(float(np.mean(neg > 0.80)), 4), "tpr_at_0.80": round(float(np.mean(pos > 0.80)), 4),
        "fpr_at_0.55": round(float(np.mean(neg > 0.55)), 4), "tpr_at_0.55": round(float(np.mean(pos > 0.55)), 4),
    }


def cmd_crops(a):
    crops = collect_crops(a.dest, a.seqs)
    out = {"crops": len(crops), "identities": len({(c[0], c[1]) for c in crops}), "backends": {}}
    for b in a.backends:
        X, ms = _embed_all(crops, b, a.onnx)
        rep = crops_report(crops, X)
        rep["embed_ms_per_crop"] = round(ms, 2)
        out["backends"][b] = rep
        print(f"[reid] {b}: {json.dumps(rep)}", flush=True)
    if a.out:
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        json.dump(out, open(a.out, "w"), indent=1)
    return 0


def cmd_e2e(a):
    import cv2
    import motmetrics as mm
    from detector import HumanDetector
    from tracker import PersonTracker
    _set_backend(a.backend, a.onnx)
    import reid
    with contextlib.redirect_stdout(io.StringIO()):
        detector = HumanDetector(model_type="yolo", weights=a.weights)
    accs, names, stats = {"track": [], "gid": []}, [], {}
    for seq in a.seqs:
        seq_dir, gt_w, fps = _seq_info(a.dest, seq)
        gt = _load_gt(seq_dir)
        cap = cv2.VideoCapture(os.path.join(a.dest, "videos", f"{seq}.webm"))
        scale = gt_w / float(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        with contextlib.redirect_stdout(io.StringIO()):
            tracker = PersonTracker()
            idm = reid.GlobalIdentityManager()
        acc = {"track": mm.MOTAccumulator(auto_id=True), "gid": mm.MOTAccumulator(auto_id=True)}
        f, reid_ms = 0, []
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            f += 1
            if (f - 1) % a.stride:
                continue
            with contextlib.redirect_stdout(io.StringIO()):
                tracks = [tr for tr in tracker.update(frame, detector.detect(frame)) if tr[5] == 0]
                t0 = time.perf_counter()
                gids = [idm.assign_global_id(camera_id=1, track_id=int(tr[4]), frame=frame,
                                             bbox=(tr[0], tr[1], tr[2], tr[3]), object_type="person",
                                             current_time=(f - 1) / fps, active_track_count=len(tracks))
                        for tr in tracks]
                reid_ms.append((time.perf_counter() - t0) * 1000)
            pred = np.array([[x1 * scale, y1 * scale, x2 * scale, y2 * scale] for x1, y1, x2, y2, *_ in tracks],
                            dtype=float).reshape(-1, 4)
            rows = gt.get(f, [])
            tgt = np.array([r[2:] for r in rows if r[0] == "target"], dtype=float).reshape(-1, 4)
            tgt_ids = [r[1] for r in rows if r[0] == "target"]
            dis = np.array([r[2:] for r in rows if r[0] == "distractor"], dtype=float).reshape(-1, 4)
            keep = np.ones(len(pred), bool)
            if len(pred) and len(dis):
                iou_d = _iou(pred, dis).max(axis=1)
                iou_t = _iou(pred, tgt).max(axis=1) if len(tgt) else np.zeros(len(pred))
                keep = ~((iou_d >= 0.5) & (iou_d > iou_t))
            pred = pred[keep]
            ids = {"track": [int(tr[4]) for tr, k in zip(tracks, keep) if k],
                   "gid": [int(g) for g, k in zip(gids, keep) if k]}
            if len(tgt) and len(pred):
                iou = _iou(tgt, pred)
                dist = np.where(iou >= 0.5, 1.0 - iou, np.nan)
            else:
                dist = np.empty((len(tgt), len(pred)))
            for k in acc:
                acc[k].update(tgt_ids, ids[k], dist)
            # Two live tracks sharing one GID in the same frame = a guaranteed wrong merge.
            stats.setdefault(seq, {"frames": 0, "dup_gid_frames": 0})
            stats[seq]["frames"] += 1
            stats[seq]["dup_gid_frames"] += int(len(set(gids)) < len(gids))
        cap.release()
        stats[seq]["reid_ms_per_frame_median"] = round(float(np.median(reid_ms)), 2)
        for k in acc:
            accs[k].append(acc[k])
        names.append(seq)
        print(f"[reid-e2e] {seq} {stats[seq]}", flush=True)
    mh = mm.metrics.create()
    out = {"backend": a.backend, "weights": a.weights, "stride": a.stride, "per_seq": stats}
    for k in ("track", "gid"):
        summ = mh.compute_many(accs[k], names=names, generate_overall=True,
                               metrics=["mota", "idf1", "idp", "idr", "num_switches", "num_fragmentations"])
        out[k] = json.loads(summ.to_json(orient="index"))
        print(f"== ids from {k}\n" + mm.io.render_summary(summ, formatters=mh.formatters,
                                                          namemap=mm.io.motchallenge_metric_names), flush=True)
    if a.out:
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        json.dump(out, open(a.out, "w"), indent=1)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["crops", "e2e"])
    ap.add_argument("--dest", default="data/mot17")
    ap.add_argument("--seqs", default=",".join(SEQS))
    ap.add_argument("--backends", default="fallback,onnx", help="crops: comma list of fallback,onnx")
    ap.add_argument("--backend", default="onnx", help="e2e: fallback or onnx")
    ap.add_argument("--onnx", default="models/osnet_x1_0_msmt17.onnx")
    ap.add_argument("--weights", default="yolov8n.pt")
    ap.add_argument("--stride", type=int, default=2)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    a.seqs = [s.strip() for s in a.seqs.split(",") if s.strip()]
    a.backends = [s.strip() for s in a.backends.split(",") if s.strip()]
    return cmd_crops(a) if a.cmd == "crops" else cmd_e2e(a)


if __name__ == "__main__":
    sys.exit(main())
