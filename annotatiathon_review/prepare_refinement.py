"""Prepare immutable refined annotations BEFORE starting the review app."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from collections import Counter
from datetime import datetime, timezone

from .core import FrameResolver, build_candidates, atomic_json
from .refinement import VERSION, PARAMS, refine_sequence


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()


def continuous_sequences(clips):
    """Combine adjacent eligible blocks before refinement, not after."""
    sequences = []
    previous = None
    for clip in sorted(clips, key=lambda c: (c["video_id"],c["start"])):
        if previous is None or previous["video_id"] != clip["video_id"] or previous["end"]+1 != clip["start"]:
            sequences.append([])
        sequences[-1].extend(clip["frames"])
        previous = clip
    return sequences


def prepare(dataset, frames_root=None, output=None, workers=4):
    import cv2
    cv2.setNumThreads(1)
    dataset = Path(dataset).resolve()
    source = dataset / "annot" / "ebird.json"
    output = Path(output or dataset / "annot_refined").resolve()
    if output.exists():
        raise FileExistsError(f"Refined folder already exists: {output}. Choose --output for a new immutable version.")
    if output == source.parent or output.is_relative_to(source.parent):
        raise ValueError("Never write inside the original annotation folder")
    raw_bytes = source.read_bytes()
    source_hash = hashlib.sha256(raw_bytes).hexdigest()
    rows = json.loads(raw_bytes.decode("utf-8-sig"))
    clips, issues = build_candidates(rows,FrameResolver(dataset,frames_root).resolve)
    if not clips:
        raise ValueError("No complete review blocks found")
    sequences = continuous_sequences(clips)
    row_index = {id(r): i for i,r in enumerate(rows)}
    fixed, refined = list(rows), list(rows)
    metadata = {}
    counts = Counter()
    print(f"Preparing {len(clips)} blocks across {len(sequences)} contiguous sequences ({sum(map(len,sequences))} frames)",flush=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(refine_sequence,seq): seq for seq in sequences}
        completed = 0
        for future in as_completed(futures):
            seq = futures[future]
            a,b,m = future.result()
            if len(a)!=len(b) or len(a)!=len(m) or len(a)!=len(seq):
                raise ValueError("Refinement length mismatch")
            for frame,r1,r2,info in zip(seq,a,b,m):
                idx = row_index[id(frame["row"])]
                if idx in metadata:
                    raise ValueError("Duplicate processed annotation")
                fixed[idx],refined[idx] = r1,r2
                metadata[idx] = info
                counts.update(info["flags"])
                counts.update(info["landmark_status"])
            completed += len(seq)
            print(f"{completed}/{len(clips)*30} frames | {len(metadata)} processed",flush=True)
    output.parent.mkdir(parents=True,exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".refine-",dir=output.parent))
    try:
        if digest(source)!=source_hash:
            raise ValueError("Original annotations changed during preparation")
        atomic_json(stage/"ebird_eye_corrected.json",fixed)
        atomic_json(stage/"ebird.json",refined)
        atomic_json(stage/"refinement_manifest.json",{
            "version": VERSION,"parameters": PARAMS,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "raw_annotation_sha256":source_hash,"row_count":len(rows),
            "eye_corrected_sha256":digest(stage/"ebird_eye_corrected.json"),
            "refined_sha256":digest(stage/"ebird.json"),
            "candidate_blocks":len(clips),"processed_frames":len(metadata),
            "exclusions":issues,"counts":dict(counts),
            "scope":"complete eligible blocks joined across contiguous source-frame indices; excluded rows unchanged",
            "method_status":"provisional proposals; not independently validated ground truth",
            "frames":metadata})
        stage.rename(output)
    except BaseException:
        shutil.rmtree(stage,ignore_errors=True)
        raise
    print(f"Prepared {output}\n{dict(counts)}",flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset",required=True,type=Path)
    parser.add_argument("--frames-root",type=Path)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--workers",type=int,default=4)
    args = parser.parse_args()
    if not 1<=args.workers<=16:
        parser.error("--workers must be between 1 and 16")
    prepare(args.dataset,args.frames_root,args.output,args.workers)


if __name__=="__main__":
    main()
