"""Read the precomputed refinement without importing numerical dependencies."""
import hashlib
import json
from pathlib import Path


def load_refinement(folder, raw_rows, raw_hash):
    folder = Path(folder)
    if not folder.exists():
        return None
    manifest = json.loads((folder/"refinement_manifest.json").read_text(encoding="utf-8"))
    if manifest["raw_annotation_sha256"] != raw_hash or manifest["row_count"] != len(raw_rows):
        raise ValueError("Refined annotations do not match the current original annotation file")
    versions = []
    for name,key in (("ebird_eye_corrected.json","eye_corrected_sha256"),("ebird.json","refined_sha256")):
        data = (folder/name).read_bytes()
        if hashlib.sha256(data).hexdigest() != manifest[key]:
            raise ValueError(f"Refined artifact checksum mismatch: {name}")
        rows = json.loads(data)
        if len(rows)!=len(raw_rows) or any(r["image"]!=s["image"] for r,s in zip(rows,raw_rows)):
            raise ValueError("Refined annotation identity/order mismatch")
        versions.append(rows)
    if len(manifest["frames"])!=manifest["processed_frames"]:
        raise ValueError("Incomplete refinement metadata")
    return {"eye":versions[0],"refined":versions[1],"manifest":manifest}
