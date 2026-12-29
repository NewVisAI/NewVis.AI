"""Real-time capacity of THIS machine for the live analytics path.

    python -m evaluation.perf_benchmark --video data/mot17/videos/MOT17-09.webm \
        --cameras 1,2,4,8 --seconds 60 --out bench_out/perf.json

Mirrors live_analytics: one shared detector + GlobalIdentityManager +
IncidentManager, one thread per camera, each running the real
``app._process_camera_frame(..., draw=False)`` on its own CameraRuntime, as fast as
it can. Every camera loops the same video (crowded street scene, MOT17-09 by default).

Reports, per camera count: total frames/s analysed, frames/s per camera,
per-frame latency p50/p95/p99, process CPU% and RSS. Divide by the analysis rate
you need per camera (live default: 3 fps, ``analytics_fps``) to get cameras per box.

Uses a scratch DB in a temp dir. Only CPU here; GPU numbers come from gpu_benchmark.py.
"""

import argparse
import json
import os
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", required=True)
    ap.add_argument("--cameras", default="1,2,4")
    ap.add_argument("--seconds", type=float, default=45.0)
    ap.add_argument("--weights", default="yolov8n.pt")
    ap.add_argument("--out", default=None)
    ap.add_argument("--batched", action="store_true",
                    help="route detection through live_analytics' cross-camera BatchInferenceManager, as live does")
    a = ap.parse_args(argv)

    os.environ.setdefault("SENTINEL_DB_PATH", os.path.join(tempfile.mkdtemp(), "perf.db"))
    os.environ["DISABLE_AI_ENGINE"] = "1"
    sys.path.insert(0, REPO)
    import cv2
    import numpy as np
    import psutil

    import app
    from detector import HumanDetector
    from event import init_db
    init_db()
    app.init_alerts_db()

    detector = HumanDetector(model_type="yolo", weights=a.weights)
    batcher = None
    if a.batched:
        import live_analytics
        batcher = live_analytics.BatchInferenceManager()
    else:
        live_analytics = None
    identity = app.GlobalIdentityManager()
    incidents = app.IncidentManager()
    proc = psutil.Process()
    video = os.path.abspath(a.video)
    results = []

    for n in [int(x) for x in a.cameras.split(",") if x]:
        runtimes = []
        for i in range(n):
            rt = app._create_camera_runtime({"camera_id": 100 + i, "name": f"perf{i}", "source": video})
            rt.frame_skip = 1  # benchmark the analysis loop itself, frame by frame
            runtimes.append(rt)
        lat = [[] for _ in range(n)]
        sources = [cv2.VideoCapture(video) for _ in range(n)] if batcher is not None else []
        stop = time.time() + a.seconds

        def worker(idx):
            rt = runtimes[idx]
            while time.time() < stop:
                t0 = time.perf_counter()
                if batcher is None:
                    app._process_camera_frame(rt, detector, identity, incidents, "multi", draw=False)
                else:
                    # Exactly live_analytics' path: shrink to PROCESS_WIDTH, batch the
                    # detection across cameras, inject the frame, pass pre_detections.
                    src = sources[idx]
                    ok, frame = src.read()
                    if not ok:
                        src.set(1, 0)
                        ok, frame = src.read()
                    if frame.shape[1] > live_analytics.PROCESS_WIDTH:
                        sc = live_analytics.PROCESS_WIDTH / float(frame.shape[1])
                        frame = cv2.resize(frame, (live_analytics.PROCESS_WIDTH, int(frame.shape[0] * sc)))
                    rt.cap = live_analytics.FrameInjector(frame)
                    rt.finished = False
                    dets = batcher.submit(detector, frame)
                    app._process_camera_frame(rt, detector, identity, incidents, "multi",
                                              draw=False, pre_detections=dets)
                lat[idx].append((time.perf_counter() - t0) * 1000)
                if batcher is None and (rt.finished or (rt.total_frames and rt.current_frame_number + 1 >= rt.total_frames)):
                    app._seek_frame(rt.cap, 0, rt.total_frames)  # loop the clip
                    rt.finished = False

        proc.cpu_percent(None)
        t_start = time.time()
        threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(n)]
        for t in threads:
            t.start()
        rss_peak, rss_series, last = 0, [], 0.0
        while any(t.is_alive() for t in threads):
            rss = proc.memory_info().rss
            rss_peak = max(rss_peak, rss)
            if time.time() - last >= 30:  # coarse timeline, for leak spotting on long runs
                rss_series.append(round(rss / 2**20, 1))
                last = time.time()
            time.sleep(0.5)
        wall = time.time() - t_start
        cpu = proc.cpu_percent(None)
        all_lat = np.array([x for l in lat for x in l])
        row = {
            "cameras": n,
            "frames_total": int(all_lat.size),
            "fps_total": round(all_lat.size / wall, 2),
            "fps_per_camera": round(all_lat.size / wall / n, 2),
            "latency_ms_p50": round(float(np.percentile(all_lat, 50)), 1),
            "latency_ms_p95": round(float(np.percentile(all_lat, 95)), 1),
            "latency_ms_p99": round(float(np.percentile(all_lat, 99)), 1),
            "cpu_percent": round(cpu, 1),
            "rss_mb_peak": round(rss_peak / 2**20, 1),
            "rss_mb_every_30s": rss_series,
            "cores": psutil.cpu_count(),
        }
        print("[perf]", json.dumps(row), flush=True)
        results.append(row)
        for rt in runtimes:
            rt.close()

    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w") as fh:
            json.dump({"video": video, "weights": a.weights, "batched": a.batched, "results": results}, fh, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
