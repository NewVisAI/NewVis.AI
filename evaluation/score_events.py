"""Score Sentinel's event detectors against labelled footage and check the promotion gate.

This is the tool behind FEATURE_STATUS.md "Promotion gate: Beta -> Production". It answers, for each
event type: how many labelled incidents were caught (recall), how many alerts were wrong (precision),
how many false alarms per camera per day the detector would raise, all with 95% Wilson confidence
intervals, and whether the gate's footage minimums and targets are met.

Inputs
------
Ground truth CSV (human labels only, never model output), one row per labelled incident:

    video,event_type,start_s,end_s,duration_s,camera
    fall_01.mp4,fall,12.0,15.5,120,cam_gym
    normal_07.mp4,,,,3600,cam_corridor        <- negative video: no event_type, just its length

``duration_s`` is required once per video (any row). ``camera`` is optional (defaults to the video).

Predictions come from either
  * ``--pred pred.csv`` with columns ``video,event_type,start_s[,end_s]``, or
  * ``--from-db``: the ``alerts`` table, for alerts produced by the offline reprocess of the labelled
    videos (their ``video_path`` basename matches the ``video`` column; time = frame_number / fps).

Usage
-----
    python -m evaluation.score_events --gt labels.csv --from-db --fps 25 --out report.json
    python -m evaluation.score_events --gt labels.csv --pred pred.csv

Matching rule (evaluation/metrics.match_events): a prediction is a true positive if it overlaps an
unmatched labelled interval of the same type with temporal IoU >= 0.1, or starts within 2 s of it.
Duplicate alerts for one incident count as false positives: they cost the reviewer time.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import defaultdict

from evaluation.metrics import Counts, match_events, wilson

# alerts.alert_type -> evaluation event_type
ALERT_TYPE_MAP = {
    "fall_detected": "fall",
    "running_detected": "running",
    "violence_detected": "violence",
    "restricted_zone_entry": "intrusion",
    "after_hours_entry": "after_hours",
    "item_handling": "item_handling",
}

# FEATURE_STATUS.md promotion gate. recall target, max false alarms per camera per day.
GATE = {
    "fall": {"min_recall": 0.90, "max_fa_per_cam_day": 1.0},
    "running": {"min_recall": 0.80, "max_fa_per_cam_day": 5.0},
    "violence": {"min_recall": 0.70, "max_fa_per_cam_day": 2.0},
}
GATE_MIN_TRUE_EVENTS = 30
GATE_MIN_NORMAL_HOURS = 2.0


def _f(x):
    return None if x in (None, "") else float(x)


def load_ground_truth(path: str):
    """Returns (events, videos): events[(video, type)] = [(start, end)], videos[video] = meta."""
    events: dict = defaultdict(list)
    videos: dict = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            video = os.path.basename((row.get("video") or "").strip())
            if not video:
                continue
            meta = videos.setdefault(video, {"duration_s": None, "camera": video})
            if _f(row.get("duration_s")) is not None:
                meta["duration_s"] = _f(row.get("duration_s"))
            if (row.get("camera") or "").strip():
                meta["camera"] = row["camera"].strip()
            etype = (row.get("event_type") or "").strip().lower()
            if etype:
                start = _f(row.get("start_s"))
                end = _f(row.get("end_s"))
                if start is None:
                    raise ValueError(f"{path}: labelled {etype} in {video} has no start_s")
                events[(video, etype)].append((start, end if end is not None else start))
    missing = [v for v, m in videos.items() if m["duration_s"] is None]
    if missing:
        raise ValueError(f"{path}: duration_s missing for {', '.join(sorted(missing))}")
    return events, videos


def load_predictions_csv(path: str) -> dict:
    preds: dict = defaultdict(list)
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            video = os.path.basename((row.get("video") or "").strip())
            etype = ALERT_TYPE_MAP.get((row.get("event_type") or "").strip().lower(),
                                       (row.get("event_type") or "").strip().lower())
            start = _f(row.get("start_s"))
            if not video or not etype or start is None:
                continue
            end = _f(row.get("end_s"))
            preds[(video, etype)].append((start, end if end is not None else start))
    return preds


def load_predictions_db(videos: set, fps: float) -> dict:
    """Alerts whose video_path basename is one of the labelled videos."""
    from db_schema import connect_db

    preds: dict = defaultdict(list)
    conn = connect_db(validate_schema=False)
    try:
        cur = conn.cursor()
        cur.execute("SELECT alert_type, video_path, frame_number FROM alerts "
                    "WHERE video_path IS NOT NULL AND frame_number IS NOT NULL")
        for alert_type, video_path, frame_number in cur.fetchall():
            video = os.path.basename(str(video_path))
            etype = ALERT_TYPE_MAP.get(alert_type)
            if video in videos and etype:
                t = float(frame_number) / fps
                preds[(video, etype)].append((t, t))
    finally:
        conn.close()
    return preds


def score(gt_events: dict, videos: dict, preds: dict) -> dict:
    """Event-level and clip-level scores per event type, plus the promotion-gate verdict."""
    types = sorted({t for _, t in gt_events} | {t for _, t in preds})
    report = {"videos": len(videos), "footage_hours": round(sum(m["duration_s"] for m in videos.values()) / 3600, 3),
              "unlabelled_prediction_videos": sorted({v for v, _ in preds if v not in videos}),
              "event_types": {}}
    for etype in types:
        ev = Counts()
        clip = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
        fa_negative = 0
        negative_s = 0.0
        cameras_negative: set = set()
        for video, meta in videos.items():
            gt = gt_events.get((video, etype), [])
            pr = preds.get((video, etype), [])
            c = match_events(gt, pr)
            ev = ev.add(c)
            if gt and pr:
                clip["tp"] += 1
            elif gt:
                clip["fn"] += 1
            elif pr:
                clip["fp"] += 1
            else:
                clip["tn"] += 1
            if not gt:  # negative footage for this type: every alert here is a false alarm
                fa_negative += len(pr)
                negative_s += meta["duration_s"]
                cameras_negative.add(meta["camera"])
        neg_hours = negative_s / 3600
        fa_per_hour = fa_negative / neg_hours if neg_hours else None
        fa_per_cam_day = fa_per_hour * 24 if fa_per_hour is not None else None
        row = {
            "event_level": ev.report(),
            "clip_level": {**clip,
                           "fpr": round(clip["fp"] / (clip["fp"] + clip["tn"]), 4) if clip["fp"] + clip["tn"] else None,
                           "fpr_ci95": wilson(clip["fp"], clip["fp"] + clip["tn"])},
            "labelled_events": ev.tp + ev.fn,
            "negative_footage_hours": round(neg_hours, 3),
            "false_alarms_on_negative_footage": fa_negative,
            "false_alarms_per_hour": None if fa_per_hour is None else round(fa_per_hour, 3),
            "false_alarms_per_camera_day": None if fa_per_cam_day is None else round(fa_per_cam_day, 2),
        }
        row["gate"] = gate_verdict(etype, row)
        report["event_types"][etype] = row
    return report


def gate_verdict(etype: str, row: dict) -> dict:
    target = GATE.get(etype)
    if target is None:
        return {"status": "no_gate_defined"}
    reasons = []
    if row["labelled_events"] < GATE_MIN_TRUE_EVENTS:
        reasons.append(f"only {row['labelled_events']} labelled events (gate needs >= {GATE_MIN_TRUE_EVENTS})")
    if row["negative_footage_hours"] < GATE_MIN_NORMAL_HOURS:
        reasons.append(f"only {row['negative_footage_hours']} h of normal footage (gate needs >= {GATE_MIN_NORMAL_HOURS})")
    insufficient = bool(reasons)
    recall = row["event_level"]["recall"]
    fa = row["false_alarms_per_camera_day"]
    if recall is None or recall < target["min_recall"]:
        reasons.append(f"recall {recall} < target {target['min_recall']}")
    if fa is None or fa > target["max_fa_per_cam_day"]:
        reasons.append(f"false alarms/camera/day {fa} > max {target['max_fa_per_cam_day']}")
    status = "insufficient_data" if insufficient else ("fail" if reasons else "pass_pending_signoff")
    return {"status": status, "targets": target, "reasons": reasons,
            "note": "A pass still needs a named human sign-off (FEATURE_STATUS.md gate step 4)."}


def _print_summary(report: dict) -> None:
    print(f"{report['videos']} videos, {report['footage_hours']} h of footage")
    for etype, r in report["event_types"].items():
        e = r["event_level"]
        print(f"\n[{etype}]  labelled={r['labelled_events']}  TP={e['tp']} FP={e['fp']} FN={e['fn']}")
        print(f"  precision={e['precision']} CI95={e['precision_ci95']}")
        print(f"  recall   ={e['recall']} CI95={e['recall_ci95']}")
        print(f"  false alarms/camera/day={r['false_alarms_per_camera_day']} "
              f"(over {r['negative_footage_hours']} h of negative footage)")
        print(f"  gate: {r['gate']['status']}")
        for reason in r["gate"].get("reasons", []):
            print(f"    - {reason}")
    if report["unlabelled_prediction_videos"]:
        print(f"\nIgnored predictions on unlabelled videos: {report['unlabelled_prediction_videos']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gt", required=True, help="ground-truth CSV")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--pred", help="predictions CSV")
    src.add_argument("--from-db", action="store_true", help="read predictions from the alerts table")
    ap.add_argument("--fps", type=float, default=25.0, help="source fps for --from-db frame_number -> seconds")
    ap.add_argument("--out", help="write the full JSON report here")
    args = ap.parse_args(argv)

    gt_events, videos = load_ground_truth(args.gt)
    preds = load_predictions_db(set(videos), args.fps) if args.from_db else load_predictions_csv(args.pred)
    report = score(gt_events, videos, preds)
    _print_summary(report)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        print(f"\nFull report: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
