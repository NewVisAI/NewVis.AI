"""
Item-handling awareness (Beta, OFF by default): ITEM_HANDLING=1 or "item_handling": true in deployment.json.

Ported from the police-investigation-platform's rule-based "item handling" detector and adapted from
its offline, whole-recording pass to our live per-frame pipeline. It needs NO model weights.

What it flags: a tracked person who stays at one spot while their upper body keeps moving
(hands working at a shelf, counter, bag or locker) for at least ITEM_HANDLING_DWELL_S seconds.

What it does NOT do: recognise theft. Browsing shoppers, staff stocking shelves and people using a
phone look identical. Every alert is "worth a look", never an accusation, and the wording says so.
Never market this as theft detection.

Measured quality (the source repo, UCF-Crime shoplifting vs normal clips, offline version): about
15% of episodes were real incidents and about 16% of labelled incidents were found, i.e. weak.
Score it on the customer's own footage with `python -m evaluation.score_events` before any claim.

Signs (thresholds fixed in advance, not tuned on test data):
  * stayed:   feet stay within ITEM_DWELL_RADIUS x body height of where the stay began,
              for at least ITEM_HANDLING_DWELL_S seconds;
  * handling: median frame-to-frame change in the upper 60% of the person's box >= HANDLING_MIN,
              and >= HANDLING_RATIO x the change in the lower 40% (hands busy, feet still).
Movement is sampled at most SAMPLE_HZ times per second per person, on a small grey crop, so the
cost is a few hundred microseconds per sample on CPU.
"""

from __future__ import annotations

import os
import statistics
from typing import Dict, Optional, Tuple

import numpy as np

try:
    import cv2
except ImportError:  # unit tests can run the logic on synthetic crops without OpenCV
    cv2 = None

DWELL_S = float(os.environ.get("ITEM_HANDLING_DWELL_S", "8"))
DWELL_RADIUS = 0.6
HANDLING_MIN = 0.03
HANDLING_RATIO = 1.5
UPPER_SHARE = 0.6
MIN_PERSON_PX = 30
SAMPLE_HZ = 4.0
MIN_SAMPLES = 4
COOLDOWN_S = float(os.environ.get("ITEM_HANDLING_COOLDOWN_S", "60"))
STALE_S = 30.0
CROP_W, CROP_H = 32, 64

_state: Dict[Tuple, Dict] = {}
_last_fired: Dict[Tuple, float] = {}


def reset_item_handling_state() -> None:
    _state.clear()
    _last_fired.clear()


def _grey_crop(frame, bbox) -> Optional[np.ndarray]:
    h_img, w_img = frame.shape[:2]
    x1, y1, x2, y2 = (int(round(v)) for v in bbox)
    x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w_img, x2), min(h_img, y2)
    if x2 - x1 < 4 or y2 - y1 < 8:
        return None
    crop = frame[y1:y2, x1:x2]
    if cv2 is not None:
        if crop.ndim == 3:
            crop = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        crop = cv2.resize(crop, (CROP_W, CROP_H), interpolation=cv2.INTER_AREA)
    else:  # nearest-neighbour fallback (tests only)
        if crop.ndim == 3:
            crop = crop.mean(axis=2)
        ys = np.linspace(0, crop.shape[0] - 1, CROP_H).astype(int)
        xs = np.linspace(0, crop.shape[1] - 1, CROP_W).astype(int)
        crop = crop[np.ix_(ys, xs)]
    return crop.astype(np.float32) / 255.0


def check_item_handling(track_key: Tuple, global_id, bbox, video_time: float, frame) -> Optional[Dict]:
    """Feed one person observation. Returns alert details once per qualifying stay, else None."""
    x1, y1, x2, y2 = bbox
    h = y2 - y1
    if h < MIN_PERSON_PX or frame is None:
        return None
    feet = ((x1 + x2) / 2.0, float(y2))

    # forget tracks not seen for a while
    for k in [k for k, s in _state.items() if video_time - s["last_t"] > STALE_S]:
        _state.pop(k, None)

    s = _state.get(track_key)
    moved = s is not None and ((feet[0] - s["anchor"][0]) ** 2 + (feet[1] - s["anchor"][1]) ** 2) ** 0.5 > DWELL_RADIUS * h
    if s is None or moved or video_time < s["last_t"]:
        s = _state[track_key] = {"anchor": feet, "start_t": video_time, "last_t": video_time,
                                 "last_sample_t": None, "prev": None, "up": [], "low": [], "fired": False}
    s["last_t"] = video_time

    if s["last_sample_t"] is None or video_time - s["last_sample_t"] >= 1.0 / SAMPLE_HZ:
        crop = _grey_crop(frame, bbox)
        if crop is not None:
            if s["prev"] is not None:
                d = np.abs(crop - s["prev"])
                split = int(UPPER_SHARE * CROP_H)
                s["up"].append(float(d[:split].mean()))
                s["low"].append(float(d[split:].mean()))
            s["prev"] = crop
            s["last_sample_t"] = video_time

    stayed = video_time - s["start_t"]
    if s["fired"] or stayed < DWELL_S or len(s["up"]) < MIN_SAMPLES:
        return None
    if video_time - _last_fired.get(track_key, -1e9) < COOLDOWN_S:
        return None
    upper, lower = statistics.median(s["up"]), statistics.median(s["low"])
    if upper < HANDLING_MIN or upper < HANDLING_RATIO * max(lower, 1e-4):
        return None

    s["fired"] = True
    _last_fired[track_key] = video_time
    return {
        "global_id": global_id,
        "dwell_s": round(stayed, 1),
        "upper_motion": round(upper, 4),
        "lower_motion": round(lower, 4),
        "start_time": round(s["start_t"], 1),
    }
