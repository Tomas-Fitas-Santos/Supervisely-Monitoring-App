"""Relative, annotation-derived apparent motion; never an acceptance criterion."""
from collections import Counter
import math
from statistics import median


def quantile(values, q):
    ordered = sorted(values)
    if not ordered:
        return None
    pos = (len(ordered) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def visibility(row):
    return [float(v[0] if isinstance(v, (list, tuple)) else v) for v in row["joints_vis"]]


def bbox_scale(row):
    b = row["bbox"]
    if len(b) == 2:
        b = [*b[0], *b[1]]
    x1, y1, x2, y2 = map(float, b)
    return max(x2-x1, y2-y1)


def motion_metrics(clip):
    rows = [f["row"] for f in clip["frames"]]
    # One robust scale per clip: avoids apparent speed due to changing bbox sizes.
    scale = median(bbox_scale(r) for r in rows)
    transitions, peaks = [], []
    for a, b in zip(rows, rows[1:]):
        va, vb = visibility(a), visibility(b)
        distances = []
        for i in range(4):
            if va[i] > 0 and vb[i] > 0:
                x, y = map(float, a["joints"][i])
                X, Y = map(float, b["joints"][i])
                distances.append(math.hypot(X-x, Y-y)/scale)
        if len(distances) >= 2:
            transitions.append(median(distances))
            peaks.append(max(distances))
    # Less than half the transitions supported by common visible landmarks
    # is insufficient for a meaningful category.
    score = quantile(transitions, .75) if len(transitions) >= 15 else None
    return {"score": score, "peak": max(peaks, default=None),
            "valid_transitions": len(transitions), "category": "unknown"}


def classify_motion(clips):
    """Use dataset-wide tertiles; ties remain together, never forced into bins."""
    for clip in clips:
        clip["motion"] = motion_metrics(clip)
    scores = [c["motion"]["score"] for c in clips if c["motion"]["score"] is not None]
    low, high = quantile(scores, 1/3), quantile(scores, 2/3)
    for clip in clips:
        m = clip["motion"]
        s = m["score"]
        if s is not None:
            m["category"] = "slow" if s < low else "fast" if s > high else "moderate"
    return {"method": "p75_visible_keypoint_displacement_over_median_bbox_per_frame_v1",
            "slow_threshold": low, "fast_threshold": high,
            "counts": dict(Counter(c["motion"]["category"] for c in clips))}
