"""
Fall and slip/hazard detection — hybrid of the two project lineages.

Built with NO new ML model to fit CPU budgets: it works purely on the
bounding boxes the existing detector/tracker pipeline already produces.

Detection logic (transition-based, from the verified SCI implementation):
a fall is a *transition* observed over a short sliding window —
  1. the person WAS upright (aspect ratio below ASPECT_RATIO_STANDING_MAX for
     a majority of the pre-transition half of the window, so a sitting person
     whose bbox momentarily narrows cannot fake the transition),
  2. is NOW horizontal (width/height above ASPECT_RATIO_FALLEN_MIN),
  3. and their centroid dropped by at least VERTICAL_DROP_RATIO of their
     own body height within that window.
Requiring the standing→fallen transition avoids false positives on people
who are already sitting/lying when first detected.

Robustness additions (from the HackathonPro implementation):
  - EMA smoothing of bbox geometry before it enters the window, so jittery
    low-confidence boxes don't fake a transition.
  - Cooldown measured in video-time seconds (FPS-independent), per identity.

Confidence class (attached to every fired fall):
  "medium" — bbox transition matched cleanly, no other signal
  "high"   — bbox transition + pose torso confirms horizontal
             OR + post-fall stillness confirms person stayed down
             (both can be checked with stillness_status() after the fact)
  "low"    — bbox transition marginal (drop ratio only just over threshold)
Safety rule: confidence never suppresses. A "low" fall still fires.

Usage from app.py's per-track loop:

    from fall_detector import check_fall, is_currently_fallen, reset_fall_state

    fall_details = check_fall(track_key, global_id, bbox, video_time)
    if fall_details:
        alerts.raise_fall_alert(..., details=fall_details)
    if is_currently_fallen(global_id, video_time):
        label += " | FALLEN"

Call reset_fall_state() wherever the rest of the runtime state is reset
(new session / seek) so stale bbox history can't trigger false falls.
"""

import collections
import os
from typing import Dict, Optional, Tuple

WINDOW_SIZE = 8
MIN_HISTORY_FOR_FALL = 5
ASPECT_RATIO_STANDING_MAX = 0.8   # width/height below this looks upright
ASPECT_RATIO_FALLEN_MIN = 1.2     # width/height above this looks horizontal
VERTICAL_DROP_RATIO = 0.5         # centroid must drop at least this many bbox-heights
STANDING_MAJORITY = 0.6           # fraction of pre-transition samples that must be upright
ALERT_COOLDOWN_SECONDS = 5.0      # per-identity, FPS-independent
DISPLAY_WINDOW_SECONDS = 3.0      # how long the "FALLEN" label stays on screen
EMA_ALPHA = 0.25                  # smoothing for jittery low-quality bounding boxes

# v2 rule (FALL_DETECTOR=v2): window measured in video seconds, not samples, so it
# behaves the same at 5 Hz and 30 Hz. Instead of a centroid drop (which an in-place
# fall cannot satisfy), require the box to COLLAPSE in height and the head (top
# edge) to come down by a meaningful fraction of the standing height.
V2_WINDOW_SECONDS = 1.5           # a real fall completes in ~0.4-1.2 s
V2_MAX_SAMPLES = 120              # memory bound (1.5 s at 80 Hz)
V2_HEIGHT_COLLAPSE_MAX = 0.6      # latest height <= 60% of the standing height
V2_TOP_DROP_MIN = 0.3             # head drops >= 30% of the standing height
V2_TOP_DROP_HIGH = 0.6            # very clear collapse = start at "high"
V2_EMA_ALPHA = 0.5                # lighter smoothing than v1: at 0.25 the box height lags
                                  # ~0.2 s behind a real fall (UR Fall dev split: 10/15 -> 14/15)

# v3 (FALL_DETECTOR=v3) = v2 plus two paths for falls the box never shows as
# horizontal (UR Fall held-out misses): falling off a chair (never "was standing") and
# falling toward the camera (the body drops out through the bottom of the frame).
V3_COLLAPSE_H_MAX = 0.7           # pose path: raw height <= 70% of the window's reference
V3_COLLAPSE_TOP_MIN = 0.25        # ... and the head dropped >= 25% of the reference height
V3_FAST_S = 0.8                   # ... within this long (sitting down takes ~1 s; falls 0.4-0.7 s)
V3_POSE_THRESH = 0.7              # pose torso-horizontal confidence that counts as a hit
V3_POSE_HITS = 2                  # hits needed to confirm (one noisy pose frame is not enough)
V3_POSE_EVERY_S = 0.2             # pose at most every 0.2 s per candidate
V3_POSE_MAX_CHECKS = 10           # bound the pose cost of any one candidate
V3_CONFIRM_S = 2.5                # candidate expires if not confirmed by then
V3_STOOD_UP_H = 0.8               # height back above 80% = they got up, drop the candidate
V3_EXIT_TOP_MIN = 0.5             # bottom-exit path: head drops >= 50% of standing height
V3_EXIT_MAX_S = 0.6               # ... in under 0.6 s. UR Fall dev: fall-07 took 0.40 s,
                                  # deliberately getting down on the floor (adl-32) 0.80 s
V3_EXIT_H_MAX = 0.85              # ... and the box has started to shrink
V3_EDGE_FRAC = 0.015              # "touching the bottom edge" = within 1.5% of frame height

# Confidence thresholds — how the bbox drop ratio alone maps to a class
# before pose/stillness augmentation. Both signals can promote up one step.
DROP_RATIO_HIGH = 0.9             # very clear fall = start at "high"
DROP_RATIO_MEDIUM = VERTICAL_DROP_RATIO  # meets threshold = "medium"

_history: Dict[Tuple, "collections.deque"] = {}
_smoothed: Dict[Tuple, Dict[str, float]] = {}
_v3_candidates: Dict[Tuple, Dict] = {}
_last_fall_time: Dict[int, float] = {}
# global_id -> {"expiry": float, "fall_time": float, "track_key": tuple, "fall_cy": float, "fall_h": float, "confirmed": Optional[bool]}
_active_falls: Dict[int, Dict[str, object]] = {}


def reset_fall_state() -> None:
    _history.clear()
    _smoothed.clear()
    _v3_candidates.clear()
    _last_fall_time.clear()
    _active_falls.clear()


def reset_identity(track_key) -> None:
    _history.pop(track_key, None)
    _smoothed.pop(track_key, None)
    _v3_candidates.pop(track_key, None)


def is_currently_fallen(global_id: int, video_time: float) -> bool:
    record = _active_falls.get(global_id)
    if record is None:
        return False
    expiry = record.get("expiry")
    return isinstance(expiry, (int, float)) and video_time <= float(expiry)


def _bbox_metrics(bbox: Tuple[int, int, int, int]) -> Tuple[float, float, float]:
    x1, y1, x2, y2 = bbox
    width = max(1.0, float(x2 - x1))
    height = max(1.0, float(y2 - y1))
    centroid_y = (y1 + y2) / 2.0
    return width / height, centroid_y, height


def _confidence_from_drop(drop_ratio: float) -> str:
    from confidence import classify
    return classify(drop_ratio, (DROP_RATIO_MEDIUM, DROP_RATIO_HIGH))


def check_fall(
    track_key,
    global_id: int,
    bbox: Tuple[int, int, int, int],
    video_time: float,
    frame=None,
) -> Optional[Dict]:
    """
    Feed one frame's bbox for a tracked person.
    Returns a details dict the moment a fall is newly detected, else None.
    The caller is responsible for routing it into the alerts pipeline
    (alerts.raise_fall_alert) so it gets a snapshot + principal notification.

    ``frame`` is optional. When supplied AND ``POSE_VERIFY`` is enabled, a pose model
    runs on the person crop of a newly-detected fall to attach a keypoint-based
    confidence (pose_verified / pose_confidence) to the returned details. This only
    ever *augments* the fall — it never suppresses one (safety) — so callers that pass
    no frame, and the whole existing behaviour, are unchanged.
    """
    ratio, centroid_y, height = _bbox_metrics(bbox)

    import inference_config
    mode = inference_config.fall_detector_mode()
    v2 = mode in ("v2", "v3")
    v3 = mode == "v3"
    if v2 and isinstance(global_id, int) and global_id > 0 and isinstance(track_key, tuple) and track_key:
        # ByteTrack routinely drops the track at the exact moment of a fall (the
        # box changes shape too fast for its IoU match) and re-spawns a new track
        # id on the lying person; Re-ID keeps the Global ID. Keying history on
        # (camera, GID) keeps the standing -> lying transition in ONE window.
        track_key = (track_key[0], "gid", global_id)

    # EMA smoothing before the sample enters the sliding window.
    smoothed = _smoothed.get(track_key)
    alpha = V2_EMA_ALPHA if v2 else EMA_ALPHA
    if smoothed is None:
        smoothed = {"ratio": ratio, "cy": centroid_y, "h": height}
    else:
        smoothed = {
            "ratio": alpha * ratio + (1.0 - alpha) * smoothed["ratio"],
            "cy": alpha * centroid_y + (1.0 - alpha) * smoothed["cy"],
            "h": alpha * height + (1.0 - alpha) * smoothed["h"],
        }
    _smoothed[track_key] = smoothed

    maxlen = V2_MAX_SAMPLES if v2 else WINDOW_SIZE
    history = _history.get(track_key)
    if history is None or history.maxlen != maxlen:
        history = _history[track_key] = collections.deque(history or (), maxlen=maxlen)
    history.append(
        {"time": video_time, "ratio": smoothed["ratio"], "cy": smoothed["cy"], "h": smoothed["h"],
         # raw (unsmoothed) edges for v3: EMA lag hides a 0.4 s drop
         "top": float(bbox[1]), "bot": float(bbox[3]), "hr": float(max(1, bbox[3] - bbox[1]))}
    )
    if v2:
        while history and video_time - history[0]["time"] > V2_WINDOW_SECONDS:
            history.popleft()

    if len(history) < MIN_HISTORY_FOR_FALL:
        return None

    earliest = history[0]
    latest = history[-1]

    # Was-standing gate: majority of the FIRST HALF of the window must be upright.
    # This kills the "sitting person whose bbox narrows for one frame" false positive
    # that the old single-sample check could not catch.
    half = max(1, len(history) // 2)
    upright_count = sum(1 for s in list(history)[:half] if s["ratio"] < ASPECT_RATIO_STANDING_MAX)
    was_standing = (upright_count / half) >= STANDING_MAJORITY

    now_horizontal = latest["ratio"] > ASPECT_RATIO_FALLEN_MIN
    vertical_drop_ratio = (latest["cy"] - earliest["cy"]) / earliest["h"]
    if v2:
        top_earliest = earliest["cy"] - earliest["h"] / 2.0
        top_latest = latest["cy"] - latest["h"] / 2.0
        top_drop_ratio = (top_latest - top_earliest) / earliest["h"]
        height_ratio = latest["h"] / earliest["h"]
        dropped_significantly = (
            height_ratio <= V2_HEIGHT_COLLAPSE_MAX and top_drop_ratio >= V2_TOP_DROP_MIN
        )
    else:
        dropped_significantly = vertical_drop_ratio > VERTICAL_DROP_RATIO

    fired_by = "v2" if (was_standing and now_horizontal and dropped_significantly) else None
    v3_info: Dict = {}
    if fired_by is None and v3:
        fired_by, v3_info = _v3_check(track_key, history, half, was_standing, frame, bbox, video_time)
    if fired_by is None:
        return None

    last_fall = _last_fall_time.get(global_id)
    if last_fall is not None and (video_time - last_fall) < ALERT_COOLDOWN_SECONDS:
        # Cooldown: still note the person is currently fallen (extend display window)
        # but do not re-fire the alert.
        record = _active_falls.get(global_id, {})
        record["expiry"] = video_time + DISPLAY_WINDOW_SECONDS
        _active_falls[global_id] = record
        return None

    _last_fall_time[global_id] = video_time
    _active_falls[global_id] = {
        "expiry": video_time + DISPLAY_WINDOW_SECONDS,
        "fall_time": video_time,
        "track_key": track_key,
        "fall_cy": latest["cy"],
        "fall_h": max(1.0, latest["h"]),
        "confirmed": None,
    }

    details = {
        "aspect_ratio_before": round(earliest["ratio"], 2),
        "aspect_ratio_after": round(latest["ratio"], 2),
        "vertical_drop_ratio": round(vertical_drop_ratio, 2),
        "window_seconds": round(latest["time"] - earliest["time"], 2),
        "confidence_class": _confidence_from_drop(vertical_drop_ratio),
    }
    if v2:
        from confidence import classify
        details["detector"] = mode
        details["fired_by"] = fired_by
        details.update(v3_info)
        details["top_drop_ratio"] = round(top_drop_ratio, 2)
        details["height_ratio"] = round(height_ratio, 2)
        details["confidence_class"] = classify(top_drop_ratio, (V2_TOP_DROP_MIN, V2_TOP_DROP_HIGH))
        if fired_by == "v3_pose":
            details["confidence_class"] = "high" if v3_info.get("pose_confidence", 0) >= 0.85 else "medium"
        elif fired_by == "v3_bottom_exit":
            details["confidence_class"] = "medium"  # body left the frame: less evidence

    # Event-gated pose verification (POSE_VERIFY): only now — on a rare, newly-detected
    # fall — optionally run pose on the crop to attach a keypoint-based confidence.
    # It augments the details; it must never suppress the fall (a safety alert stays).
    # Kept lazy so fall_detector has no hard dependency on the pose stack.
    if frame is not None:
        try:
            import inference_config
            if inference_config.pose_verify():
                import pose_verify
                pose_details = pose_verify.verify_fall(frame, bbox)
                details.update(pose_details)
                # Pose torso confirm can promote medium -> high (never demote).
                if pose_details.get("pose_verified") is True and details["confidence_class"] == "medium":
                    details["confidence_class"] = "high"
        except Exception:
            pass  # pose is best-effort; the fall alert stands regardless

    return details


def _v3_check(track_key, history, half, was_standing, frame, bbox, now):
    """v3's extra fall paths. Returns (fired_by or None, extra details).

    Reference = the first half of the window (max raw height, highest raw top), so a
    person who was SEATED is a valid starting posture for the pose path.
    """
    samples = list(history)
    first = samples[:half]
    ref_h = max(s["hr"] for s in first)
    ref_top = min(s["top"] for s in first)
    cur = samples[-1]
    top_drop = (cur["top"] - ref_top) / ref_h
    h_ratio = cur["hr"] / ref_h

    def drop_started(level):
        # time of the last sample still above `level` (fraction of ref height): drop onset
        t0 = samples[0]["time"]
        for s_ in samples:
            if (s_["top"] - ref_top) / ref_h < level:
                t0 = s_["time"]
        return t0

    # Path 1: falling toward the camera; the body leaves through the bottom edge,
    # so the box never turns horizontal and the detector loses it a moment later.
    frame_h = getattr(frame, "shape", (None,))[0] if frame is not None else None
    if (frame_h and was_standing
            and cur["bot"] >= frame_h - max(2.0, V3_EDGE_FRAC * frame_h)
            and top_drop >= V3_EXIT_TOP_MIN and h_ratio <= V3_EXIT_H_MAX
            and now - drop_started(0.15) <= V3_EXIT_MAX_S):
        _v3_candidates.pop(track_key, None)
        if os.environ.get("SENTINEL_FALL_DEBUG") == "1":
            print(f"[fall-v3-exit] t={now:.2f} onset15={drop_started(0.15):.2f} top_drop={top_drop:.2f} "
                  f"h={h_ratio:.2f} bot={cur['bot']:.0f}/{frame_h}", flush=True)
        return "v3_bottom_exit", {"top_drop_ratio_raw": round(top_drop, 2), "height_ratio_raw": round(h_ratio, 2)}

    # Path 2: fast collapse (any start posture) confirmed by pose: torso horizontal.
    # Opt-in (FALL_V3_POSE=1): on UR Fall dev it caught no fall that v2 missed and fired
    # on a person bending over to pick something up (adl-05).
    import inference_config
    if not inference_config.fall_v3_pose():
        return None, {}
    cand = _v3_candidates.get(track_key)
    if (cand is None and h_ratio <= V3_COLLAPSE_H_MAX and top_drop >= V3_COLLAPSE_TOP_MIN
            and now - drop_started(0.1) <= V3_FAST_S):
        cand = _v3_candidates[track_key] = {"t": now, "ref_h": ref_h, "hits": 0, "checks": 0,
                                            "last": -1e9, "best": 0.0}
    if cand is None:
        return None, {}
    if now - cand["t"] > V3_CONFIRM_S or cur["hr"] > V3_STOOD_UP_H * cand["ref_h"]:
        _v3_candidates.pop(track_key, None)
        return None, {}
    if frame is None or cand["checks"] >= V3_POSE_MAX_CHECKS or now - cand["last"] < V3_POSE_EVERY_S:
        return None, {}
    cand["checks"] += 1
    cand["last"] = now
    try:
        import pose_verify
        pv = pose_verify.verify_fall(frame, bbox, thresh=V3_POSE_THRESH)
    except Exception:
        return None, {}
    cand["best"] = max(cand["best"], float(pv.get("pose_confidence") or 0.0))
    if os.environ.get("SENTINEL_FALL_DEBUG") == "1":
        print(f"[fall-v3] t={now:.2f} cand_t={cand['t']:.2f} pose={pv.get('pose_confidence')} "
              f"top_drop={top_drop:.2f} h={h_ratio:.2f} onset={drop_started(0.1):.2f}", flush=True)
    if pv.get("pose_verified") is True:
        cand["hits"] += 1
    if cand["hits"] >= V3_POSE_HITS:
        _v3_candidates.pop(track_key, None)
        return "v3_pose", {"pose_confidence": round(cand["best"], 3), "pose_checks": cand["checks"],
                           "top_drop_ratio_raw": round(top_drop, 2), "height_ratio_raw": round(h_ratio, 2)}
    return None, {}


def stillness_status(global_id: int, video_time: float) -> Optional[Dict]:
    """Post-fall stillness check.

    After a fall has fired for ``global_id``, once ``FALL_STILLNESS_SECONDS`` of
    video-time have elapsed we compare the most recent smoothed bbox centroid to
    the centroid at the moment of the fall. If the person stayed within
    ``fall_stillness_movement_ratio`` body-heights, stillness is confirmed and the
    fall is upgraded to "high" confidence. If they moved beyond that (got back up,
    ran off), stillness is refuted and confidence is downgraded to "low".

    Returns ``None`` while the fall is not yet due for evaluation, and returns the
    same dict again on repeat calls after evaluation (caller can dedup by
    ``confirmed`` field). The caller wires this from the live per-track loop; it
    reads only existing state, no new per-track dict.
    """
    record = _active_falls.get(global_id)
    if record is None:
        return None
    if record.get("confirmed") is not None:
        return {
            "stillness_confirmed": bool(record["confirmed"]),
            "confidence_class": str(record.get("post_confidence_class", "medium")),
        }

    import inference_config
    window = inference_config.fall_stillness_seconds()
    move_ratio_limit = inference_config.fall_stillness_movement_ratio()

    fall_time = float(record.get("fall_time", video_time))
    if (video_time - fall_time) < window:
        return None

    track_key = record.get("track_key")
    smoothed = _smoothed.get(track_key) if track_key is not None else None
    if smoothed is None:
        # Track was lost during the window — treat as unknown; leave the alert as-is.
        record["confirmed"] = False
        record["post_confidence_class"] = "medium"
        return {"stillness_confirmed": False, "confidence_class": "medium"}

    fall_cy = float(record.get("fall_cy", smoothed["cy"]))
    fall_h = float(record.get("fall_h", max(1.0, smoothed["h"])))
    movement = abs(smoothed["cy"] - fall_cy) / max(1.0, fall_h)

    still = movement <= move_ratio_limit
    if still:
        record["confirmed"] = True
        record["post_confidence_class"] = "high"
    else:
        record["confirmed"] = False
        record["post_confidence_class"] = "low"
    return {
        "stillness_confirmed": still,
        "confidence_class": record["post_confidence_class"],
    }
