"""UR Fall Detection Dataset -> Sentinel ground-truth CSV (internal benchmarking only).

Dataset: Kwolek & Kepski, University of Rzeszow — 30 falls + 40 activities of daily
living (ADL), 640x480 RGB from a side-view camera (cam0). Research / non-commercial
licence: fine for internal accuracy work, do NOT publish scores without permission.

    python -m evaluation.datasets.urfall download --dest data/urfall
    python -m evaluation.datasets.urfall rgb      --dest data/urfall
    python -m evaluation.datasets.urfall labels   --dest data/urfall
    python -m evaluation.run_benchmark --videos data/urfall/rgb --gt data/urfall/labels.csv --fps 30

The published cam0 .mp4 files are 640x240: depth map on the LEFT, RGB on the RIGHT.
CCTV only has RGB (and YOLO would hallucinate people in the depth map), so `rgb`
writes the right-hand 320x240 half to DEST/rgb/ under the same file names.

Labels come from the dataset's per-frame CSVs (urfall-cam0-falls.csv,
urfall-cam0-adls.csv): columns are sequence, frame, label, then depth features we
ignore. label -1 = not lying, 0 = transitional pose (falling), 1 = lying on floor.

A fall's GT interval starts at the first transitional/lying frame and ends at the
first "lying" frame + 1 s. The scorer matches a point alert when it fires within
2 s of that start. ADL videos contribute normal (negative) footage only, so every
fall alert on them is a false alarm. Some ADLs end with the person lying down on
purpose; those are exactly the hard negatives we want.
"""

import argparse
import csv
import os
import sys
import urllib.request
from collections import defaultdict

BASE = "https://fenix.ur.edu.pl/~mkepski/ds/data/"
N_FALLS, N_ADLS = 30, 40
LABEL_FILES = ("urfall-cam0-falls.csv", "urfall-cam0-adls.csv")


def video_names():
    return ([f"fall-{i:02d}-cam0.mp4" for i in range(1, N_FALLS + 1)]
            + [f"adl-{i:02d}-cam0.mp4" for i in range(1, N_ADLS + 1)])


def download(dest: str) -> int:
    os.makedirs(dest, exist_ok=True)
    failed = []
    for name in list(LABEL_FILES) + video_names():
        path = os.path.join(dest, name)
        if os.path.exists(path) and os.path.getsize(path) > 0:
            continue
        try:
            with urllib.request.urlopen(BASE + name, timeout=120) as r, open(path + ".part", "wb") as fh:
                fh.write(r.read())
            os.replace(path + ".part", path)
            print(f"[urfall] {name}", flush=True)
        except Exception as e:  # keep going; report at the end
            failed.append(f"{name}: {e}")
    if failed:
        print("[urfall] FAILED:\n  " + "\n  ".join(failed))
    return 1 if failed else 0


def extract_rgb(dest: str) -> int:
    import cv2
    out_dir = os.path.join(dest, "rgb")
    os.makedirs(out_dir, exist_ok=True)
    for name in video_names():
        src, dst = os.path.join(dest, name), os.path.join(out_dir, name)
        if not os.path.exists(src) or os.path.exists(dst):
            continue
        cap = cv2.VideoCapture(src)
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        half = w // 2
        writer = cv2.VideoWriter(dst + ".part.mp4", cv2.VideoWriter_fourcc(*"mp4v"), fps, (w - half, h))
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            writer.write(frame[:, half:])
        cap.release()
        writer.release()
        os.replace(dst + ".part.mp4", dst)
    print(f"[urfall] RGB halves -> {out_dir}")
    return 0


def _video_meta(path: str):
    import cv2
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    cap.release()
    return fps, n


def _read_frame_labels(path: str):
    """{sequence: {frame: label}} from a UR Fall per-frame CSV (no header)."""
    out = defaultdict(dict)
    with open(path, newline="") as fh:
        for row in csv.reader(fh):
            if len(row) < 3:
                continue
            try:
                out[row[0].strip()][int(float(row[1]))] = int(float(row[2]))
            except ValueError:
                continue  # header or junk line
    return out


def build_labels(dest: str, out_csv: str, fps_override: float = 0.0) -> int:
    falls = _read_frame_labels(os.path.join(dest, LABEL_FILES[0]))
    rows, skipped = [], []
    for name in video_names():
        path = os.path.join(dest, name)
        if not os.path.exists(path):
            skipped.append(name)
            continue
        fps, n = _video_meta(path)
        fps = fps_override or fps
        duration = round(n / fps, 3) if n else ""
        seq = name.replace("-cam0.mp4", "")
        if seq.startswith("fall-"):
            labels = falls.get(seq)
            if not labels:
                skipped.append(f"{name} (no frame labels)")
                continue
            onset = min((f for f, l in labels.items() if l in (0, 1)), default=None)
            lying = min((f for f, l in labels.items() if l == 1), default=onset)
            if onset is None:
                skipped.append(f"{name} (no fall frames)")
                continue
            # Dataset frame numbers are 1-based.
            start = (onset - 1) / fps
            end = (lying - 1) / fps + 1.0
            rows.append([name, "fall", round(start, 3), round(end, 3), duration, "urfall_cam0"])
        else:
            rows.append([name, "", "", "", duration, "urfall_cam0"])
    os.makedirs(os.path.dirname(os.path.abspath(out_csv)), exist_ok=True)
    with open(out_csv, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["video", "event_type", "start_s", "end_s", "duration_s", "camera"])
        w.writerows(rows)
    print(f"[urfall] wrote {len(rows)} rows -> {out_csv}")
    if skipped:
        print("[urfall] skipped: " + ", ".join(skipped))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["download", "rgb", "labels"])
    ap.add_argument("--dest", default="data/urfall")
    ap.add_argument("--out", default=None)
    ap.add_argument("--fps", type=float, default=0.0, help="override video fps (default: read from file)")
    a = ap.parse_args(argv)
    if a.cmd == "download":
        return download(a.dest)
    if a.cmd == "rgb":
        return extract_rgb(a.dest)
    return build_labels(a.dest, a.out or os.path.join(a.dest, "labels.csv"), a.fps)


if __name__ == "__main__":
    sys.exit(main())
