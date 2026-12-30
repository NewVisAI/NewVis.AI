"""Run labelled videos through the real offline pipeline and score them, internally.

    python -m evaluation.run_benchmark --videos DIR --gt labels.csv --fps 30 \
        --modes v1,v2 --out bench_out/

For each fall-detector mode it starts a fresh worker process with its own scratch
SQLite DB (SENTINEL_DB_PATH, set before any project import), runs every video
named in the GT CSV through ``app.process_video_headless`` (detector -> ByteTrack
-> Re-ID -> events -> alerts, exactly the Upload-tab path), then scores the
alerts with ``evaluation.score_events --from-db``. Reports land in
``OUT/<mode>/report.json``, with a side-by-side summary printed at the end.

The live DB, alert_snapshots/ and alert_clips/ are never touched: each worker
runs with OUT/<mode>/ as its working directory and snapshots redirected there.

Detector weights default to yolov8n.pt because that is what live_analytics
runs. ``process_video_headless`` itself hard-codes yolov8s.pt; scoring that
would measure a model the site doesn't run.
"""

import argparse
import csv
import json
import os
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _videos_in_gt(gt_path):
    with open(gt_path, newline="", encoding="utf-8") as fh:
        seen = []
        for row in csv.DictReader(fh):
            v = (row.get("video") or "").strip()
            if v and v not in seen:
                seen.append(v)
    return seen


def _worker(args) -> int:
    # Env (SENTINEL_DB_PATH, FALL_DETECTOR, ...) is already set by the parent.
    sys.path.insert(0, REPO)
    import alerts
    alerts.SNAPSHOT_DIR = os.path.join(os.getcwd(), "alert_snapshots")
    import app
    from detector import HumanDetector

    weights = args.weights

    class _BenchDetector(HumanDetector):
        def __init__(self, model_type="yolo", weights_=None, **kw):
            super().__init__(model_type=model_type, weights=weights)

    app.HumanDetector = _BenchDetector

    videos = _videos_in_gt(args.gt)
    timings = {}
    for i, name in enumerate(videos, 1):
        path = os.path.join(args.videos, name)
        if not os.path.exists(path):
            print(f"[bench] MISSING {path}", flush=True)
            continue
        t0 = time.time()
        app.process_video_headless(path)
        timings[name] = round(time.time() - t0, 2)
        print(f"[bench] {i}/{len(videos)} {name} {timings[name]}s", flush=True)
    with open("timings.json", "w") as fh:
        json.dump(timings, fh, indent=1)

    from evaluation import score_events
    return score_events.main(["--gt", args.gt, "--from-db", "--fps", str(args.fps),
                              "--out", "report.json"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--videos", required=True, help="directory holding the videos named in --gt")
    ap.add_argument("--gt", required=True, help="ground-truth CSV (evaluation/labels_template.csv format)")
    ap.add_argument("--fps", type=float, default=30.0, help="source fps (frame_number -> seconds)")
    ap.add_argument("--modes", default="v1,v2", help="FALL_DETECTOR modes to compare")
    ap.add_argument("--weights", default="yolov8n.pt", help="detector weights (default: what live runs)")
    ap.add_argument("--out", default="bench_out")
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    args.gt = os.path.abspath(args.gt)
    args.videos = os.path.abspath(args.videos)
    if not os.path.isabs(args.weights) and os.path.exists(os.path.join(REPO, args.weights)):
        args.weights = os.path.join(REPO, args.weights)

    if args.worker:
        return _worker(args)

    summary = {}
    for mode in [m.strip() for m in args.modes.split(",") if m.strip()]:
        out = os.path.abspath(os.path.join(args.out, mode))
        os.makedirs(out, exist_ok=True)
        db = os.path.join(out, "bench.db")
        if os.path.exists(db):
            os.remove(db)  # alerts from a previous run would be double-counted
        env = dict(os.environ, SENTINEL_DB_PATH=db, FALL_DETECTOR=mode,
                   DISABLE_AI_ENGINE="1", PYTHONPATH=REPO + os.pathsep + os.environ.get("PYTHONPATH", ""))
        cmd = [sys.executable, "-m", "evaluation.run_benchmark", "--worker",
               "--videos", args.videos, "--gt", args.gt, "--fps", str(args.fps),
               "--weights", args.weights, "--out", out]
        print(f"\n===== FALL_DETECTOR={mode} -> {out}", flush=True)
        log_path = os.path.join(out, "run.log")
        with open(log_path, "w") as log:
            subprocess.run(cmd, cwd=out, env=env, stdout=log, stderr=subprocess.STDOUT)
        rep = os.path.join(out, "report.json")
        if os.path.exists(rep):
            with open(rep) as fh:
                summary[mode] = json.load(fh)
        else:
            print(f"[bench] {mode}: no report, see {log_path}")

    print(f"\n{'mode':>4} {'event':<14} {'TP':>3} {'FP':>3} {'FN':>3} {'prec':>6} {'recall':>6} {'f1':>6}  clip-FPR")
    for mode, rep in summary.items():
        for etype, row in rep.get("event_types", {}).items():
            e = row["event_level"]
            print(f"{mode:>4} {etype:<14} {e['tp']:>3} {e['fp']:>3} {e['fn']:>3} "
                  f"{str(e['precision']):>6} {str(e['recall']):>6} {str(e.get('f1')):>6}  "
                  f"{row['clip_level']['fpr']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
