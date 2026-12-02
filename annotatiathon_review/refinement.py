"""Offline, conservative annotation proposals from human labels and image motion.

No evaluated model or One Euro filter is used. Work in original image pixels.
Parameters are provisional development settings, not validated test parameters.
"""
from __future__ import annotations

import copy
from statistics import median

import cv2
import numpy as np

VERSION = "visibility-flow-v1"
EYES = (1, 2)
PARAMS = {
    "flow_fb_px": 1.5, "flow_patch": 15, "flow_levels": 3, "flow_crop_margin_px": 128,
    "eye_margin_fraction": 0.06, "eye_match_fraction": 0.12,
    "visible_agreement_fraction": 0.06, "visible_max_fraction": 0.08,
    "visible_blend": 0.4, "occlusion_max_frames": 12,
    "occlusion_agreement_fraction": 0.10, "occlusion_max_fraction": 0.20,
    "occlusion_blend": 0.5, "similarity_residual_fraction": 0.05,
    "anchor_flow_fraction": 0.10, "similarity_min_scale": 0.8,
    "similarity_max_scale": 1.25,
}


def vis(row):
    return np.asarray(row["joints_vis"], dtype=float).reshape(4)


def swap_eyes(row):
    """Keep the original row untouched; swap known per-landmark labels."""
    result = copy.deepcopy(row)
    for name in ("joints", "joints_vis", "joints_valid", "joints_3d", "joints_confidence", "joints_weight"):
        values = result.get(name)
        if isinstance(values, list) and len(values) == 4:
            values[1], values[2] = values[2], values[1]
    return result


def head_scale(rows):
    # Median within-frame visible-landmark diameter; no full-body scale assumption.
    values = []
    for row in rows:
        p = np.asarray(row["joints"], dtype=float)
        idx = np.flatnonzero(vis(row) > 0)
        if len(idx) >= 2:
            values.append(max(np.linalg.norm(p[i]-p[j]) for i in idx for j in idx))
    return max(2.0, float(median(values))) if values else 2.0


def read_gray(path):
    # imdecode also supports Windows paths containing non-ASCII characters.
    with open(path, "rb") as stream:
        return cv2.imdecode(np.frombuffer(stream.read(), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)


def lk(a, b, points, visible):
    result = np.full((4, 2), np.nan)
    if a is None or b is None or a.shape != b.shape:
        return result
    h, w = a.shape
    valid = np.flatnonzero((visible > 0) & (points[:,0] >= 2) & (points[:,0] < w-2)
                           & (points[:,1] >= 2) & (points[:,1] < h-2))
    if not len(valid):
        return result
    p = points[valid].astype(np.float32).reshape(-1, 1, 2)
    opts = dict(winSize=(PARAMS["flow_patch"],)*2, maxLevel=PARAMS["flow_levels"],
                criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, .01),
                minEigThreshold=1e-4)
    try:
        q, ok, _ = cv2.calcOpticalFlowPyrLK(a, b, p, None, **opts)
        if q is None or ok is None or not np.isfinite(q).all():
            return result
        r, back_ok, _ = cv2.calcOpticalFlowPyrLK(b, a, q, None, **opts)
        if r is None or back_ok is None:
            return result
        q, r, p = q.reshape(-1,2), r.reshape(-1,2), p.reshape(-1,2)
        good = (ok.reshape(-1)>0) & (back_ok.reshape(-1)>0)
        good &= np.isfinite(q).all(axis=1) & np.isfinite(r).all(axis=1)
        good &= np.linalg.norm(r-p, axis=1) <= PARAMS["flow_fb_px"]
        good &= (q[:,0]>=0)&(q[:,0]<w)&(q[:,1]>=0)&(q[:,1]<h)
        result[valid[good]] = q[good]
    except cv2.error:
        pass
    return result


def image_tracks(frames):
    """Stream images; memory usage is two grayscale images plus sparse tracks."""
    n = len(frames)
    fwd = np.full((n-1,4,2), np.nan)
    bwd = np.full_like(fwd, np.nan)
    sizes = []
    prev = None
    for i, frame in enumerate(frames):
        gray = read_gray(frame["path"])
        if gray is None:
            raise ValueError(f"Cannot decode source frame: {frame['path']}")
        sizes.append((gray.shape[1],gray.shape[0]))
        if i and prev.shape == gray.shape:
            a, b = frames[i-1]["row"], frame["row"]
            pa,pb = np.asarray(a["joints"],float),np.asarray(b["joints"],float)
            va,vb = vis(a),vis(b)
            # Fixed crop shared by the two frames, with full-resolution pixels,
            # including both annotated positions and pyramid search margins.
            # This accelerates LK without imposing a motion-following warp.
            points = np.concatenate((pa[va>0],pb[vb>0]))
            if len(points):
                h,w = gray.shape
                margin = PARAMS["flow_crop_margin_px"]
                low = np.maximum(0,np.floor(points.min(axis=0)-margin)).astype(int)
                high = np.minimum([w,h],np.ceil(points.max(axis=0)+margin+1)).astype(int)
                x,y = low
                X,Y = high
                if X-x>=32 and Y-y>=32:
                    offset = np.asarray([x,y],float)
                    fwd[i-1] = lk(prev[y:Y,x:X],gray[y:Y,x:X],pa-offset,va)+offset
                    bwd[i-1] = lk(gray[y:Y,x:X],prev[y:Y,x:X],pb-offset,vb)+offset
                    continue_frame = False
                else:
                    continue_frame = True
            else:
                continue_frame = True
            if continue_frame:
                fwd[i-1] = lk(prev,gray,pa,va)
                bwd[i-1] = lk(gray,prev,pb,vb)
        prev = gray
    return fwd, bwd, sizes


def eye_edge(a,b,va,vb,forward,backward,scale):
    """Relative identity parity from two directional image tracks.

    No rule based on horizontal eye order. Compare each tracked visible eye
    against both eye positions, and require the preferred target to be visible.
    Require all informative tracks to agree, including both directions.
    """
    votes = []
    tol = max(1.0, PARAMS["eye_match_fraction"] * scale)
    margin = max(0.75, PARAMS["eye_margin_fraction"] * scale)
    for source_vis, target_vis, track, target in (
            (va,vb,forward,b), (vb,va,backward,a)):
        direction = []
        for j in EYES:
            if source_vis[j] <= 0 or not np.isfinite(track[j]).all():
                continue
            d0 = np.linalg.norm(track[j]-target[j])
            d1 = np.linalg.norm(track[j]-target[3-j])
            if abs(d0-d1) < margin or min(d0,d1) > tol:
                continue
            parity = int(d1 < d0)
            k = 3-j if parity else j
            if target_vis[k] > 0:
                direction.append(parity)
        if not direction or len(set(direction)) != 1:
            return None
        votes.extend(direction)
    return votes[0] if votes and len(set(votes)) == 1 else None


def resolve_eyes(rows, fwd, bwd, scale):
    """Correct bounded inversions only, using two trustworthy switch boundaries.

    Relative evidence does not establish absolute anatomical identity. The
    original labels at the ends of each supported component are the anchors.
    Ambiguous, persistent, or unanchored reversals are flagged, not forced.
    """
    p = np.asarray([r["joints"] for r in rows],float)
    v = np.asarray([vis(r) for r in rows])
    edges = [eye_edge(p[t],p[t+1],v[t],v[t+1],fwd[t],bwd[t],scale)
             for t in range(len(rows)-1)]
    swap = np.zeros(len(rows),bool)
    flags = [[] for _ in rows]
    begin = 0
    for end in [i for i,e in enumerate(edges) if e is None]+[len(rows)-1]:
        transitions = edges[begin:end]
        parity = [0]
        for e in transitions:
            parity.append(parity[-1]^e)
        # Both endpoints agree on original labels and the swapped state is
        # a minority of the supported component. Otherwise no automatic edit.
        if parity[-1] == 0 and sum(parity) < len(parity)/2:
            for j,x in enumerate(parity,begin):
                swap[j] = bool(x)
        elif any(parity):
            for j in range(begin,end+1):
                flags[j].append("eye_identity_ambiguous")
        begin=end+1
    # Flag an unsupported discontinuity if swapping appears substantially
    # closer geometrically. This is a review hint, not an automatic change.
    for t,e in enumerate(edges):
        if e is not None:
            continue
        same = np.linalg.norm(p[t,list(EYES)]-p[t+1,list(EYES)],axis=1).sum()
        cross = np.linalg.norm(p[t,list(EYES)]-p[t+1,[2,1]],axis=1).sum()
        if same-cross > max(2., .20*scale):
            for i in (t,t+1):
                if "eye_identity_ambiguous" not in flags[i]:
                    flags[i].append("eye_identity_ambiguous")
    fixed = [swap_eyes(r) if swap[i] else copy.deepcopy(r) for i,r in enumerate(rows)]
    fwd = fwd.copy()
    bwd = bwd.copy()
    for i,changed in enumerate(swap):
        if changed:
            flags[i].append("eye_labels_swapped")
            if i < len(fwd):
                fwd[i,[1,2]] = fwd[i,[2,1]]
            if i:
                bwd[i-1,[1,2]] = bwd[i-1,[2,1]]
    return fixed, fwd, bwd, flags


def fit_similarity(a,b,weights,scale):
    """Weighted orientation-preserving 2D similarity. Never enforce rigid distances."""
    if len(a) < 2:
        return None
    w = np.asarray(weights,float)
    w /= w.sum()
    ca,cb = (a*w[:,None]).sum(0),(b*w[:,None]).sum(0)
    x,y = a-ca,b-cb
    spread = (w*np.sum(x*x,axis=1)).sum()
    if spread < max(.5, (.04*scale)**2):
        return None
    u,s,vt = np.linalg.svd((x*w[:,None]).T@y)
    d = np.eye(2)
    d[-1,-1] = np.sign(np.linalg.det(u@vt))
    R = u@d@vt
    factor = float(np.sum(s*np.diag(d))/spread)
    if not PARAMS["similarity_min_scale"] <= factor <= PARAMS["similarity_max_scale"]:
        return None
    M = factor*R
    offset = cb-ca@M
    residual = np.linalg.norm(a@M+offset-b,axis=1)
    if np.max(residual) > max(1.,PARAMS["similarity_residual_fraction"]*scale):
        return None
    return M,offset


def refine_tracks(rows, fwd, bwd, sizes):
    """Refine a contiguous sequence; preserve visibility and record provenance."""
    scale = head_scale(rows)
    fixed, fwd, bwd, flags = resolve_eyes(rows,fwd,bwd,scale)
    raw = np.asarray([r["joints"] for r in fixed],float)
    v = np.asarray([vis(r) for r in fixed])
    p = raw.copy()
    n = len(rows)
    status = [["visible_unchanged" if v[t,j]>0 else "occluded_uncertain"
               for j in range(4)] for t in range(n)]
    agree = max(.75,PARAMS["visible_agreement_fraction"]*scale)
    bound = max(1.,PARAMS["visible_max_fraction"]*scale)
    # Both neighbouring image predictions must agree. Local linear estimate
    # contributes only when consistent with that image evidence. This does
    # not globally low-pass the trajectory or force unsupported rapid turns.
    for t in range(1,n-1):
        for j in range(4):
            if min(v[t-1:t+2,j]) <= 0 or "eye_identity_ambiguous" in flags[t] and j in EYES:
                continue
            a,b = fwd[t-1,j],bwd[t,j]
            if not np.isfinite([a,b]).all() or np.linalg.norm(a-b)>agree:
                continue
            target = (a+b)/2
            local = (raw[t-1,j]+raw[t+1,j])/2
            if np.linalg.norm(local-target) <= agree:
                target = (2*target+local)/3
            delta = target-raw[t,j]
            distance = np.linalg.norm(delta)
            if distance>bound:
                flags[t].append(f"visible_disagreement_{j}")
                continue
            if distance < .1:
                continue
            # Fully visible coordinates receive smaller edits than partially visible.
            weight = PARAMS["visible_blend"] * (.65 if v[t,j]==1 else 1.)
            p[t,j] += weight*delta
            status[t][j] = "visible_image_supported"
    # Estimate only from anchors with both forward and backward image support.
    transforms = []
    anchor_tol = max(1.,PARAMS["anchor_flow_fraction"]*scale)
    for t in range(n-1):
        anchor = (v[t]>0)&(v[t+1]>0)
        anchor &= np.isfinite(fwd[t]).all(axis=1)&np.isfinite(bwd[t]).all(axis=1)
        anchor &= np.linalg.norm(fwd[t]-p[t+1],axis=1)<=anchor_tol
        anchor &= np.linalg.norm(bwd[t]-p[t],axis=1)<=anchor_tol
        if "eye_identity_ambiguous" in flags[t] or "eye_identity_ambiguous" in flags[t+1]:
            anchor[list(EYES)] = False
        transforms.append(fit_similarity(p[t,anchor],p[t+1,anchor],
                          np.minimum(v[t,anchor],v[t+1,anchor]),scale))
    # Short, two-sided occlusions only. No long extrapolation or single anchor.
    for j in range(4):
        t = 0
        while t<n:
            if v[t,j]>0:
                t+=1
                continue
            start=t
            while t<n and v[t,j]==0:
                t+=1
            end=t
            if start==0 or end==n or end-start>PARAMS["occlusion_max_frames"]:
                continue
            if j in EYES and any("eye_identity_ambiguous" in flags[i] for i in range(start-1,end+1)):
                continue
            ts = transforms[start-1:end]
            if any(x is None for x in ts):
                continue
            left=[p[start-1,j].copy()]
            for M,o in ts:
                left.append(left[-1]@M+o)
            right=[p[end,j].copy()]
            for M,o in reversed(ts):
                right.append((right[-1]-o)@np.linalg.inv(M))
            right=right[::-1]
            # Require both directions to agree throughout, including anchors.
            if max(np.linalg.norm(a-b) for a,b in zip(left,right))>max(1.,PARAMS["occlusion_agreement_fraction"]*scale):
                continue
            for i in range(start,end):
                k=i-start+1
                weight=k/(end-start+1)
                target=(1-weight)*left[k]+weight*right[k]
                delta=target-raw[i,j]
                if np.linalg.norm(delta)>max(1.,PARAMS["occlusion_max_fraction"]*scale):
                    flags[i].append(f"occluded_disagreement_{j}")
                    continue
                p[i,j]+=PARAMS["occlusion_blend"]*delta
                status[i][j]="occluded_inferred"
    refined=[]
    metadata=[]
    for i,row in enumerate(fixed):
        w,h=sizes[i]
        for j in range(4):
            if not (0<=p[i,j,0]<w and 0<=p[i,j,1]<h):
                p[i,j]=raw[i,j]
                status[i][j]="out_of_bounds_unresolved"
                flags[i].append(f"out_of_bounds_{j}")
        r=copy.deepcopy(row)
        r["joints"]=p[i].tolist()
        refined.append(r)
        metadata.append({"flags":flags[i],"landmark_status":status[i],
                         "eye_swapped":"eye_labels_swapped" in flags[i],
                         "head_scale_px":scale,
                         "refinement_delta_px":np.linalg.norm(p[i]-raw[i],axis=1).tolist(),
                         "occluded_are_inferred_or_uncertain":True})
    return fixed,refined,metadata


def refine_sequence(frames):
    fwd,bwd,sizes=image_tracks(frames)
    return refine_tracks([f["row"] for f in frames],fwd,bwd,sizes)
