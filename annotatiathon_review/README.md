# Annotatiathon video clip review

Local browser application. No cloud service, database server or additional Python packages required. Run it from the Annotatiathon repository root using Python 3.10+.

This standalone tool lives only on the dedicated review branch and does not use or alter the event server, database, Supervisely credentials or production services.

## Windows (PowerShell)

```powershell
python -m annotatiathon_review --dataset "E:\Annotatiathon 2026\BirdGaze_Annotatiathon_2026"
```

If the merged dataset does not contain local eBird images, supply the original frame directory:

```powershell
python -m annotatiathon_review --dataset "E:\Annotatiathon 2026\BirdGaze_Annotatiathon_2026" --frames-root "E:\Official-Annotatiathon-Dataset\Official Annotatiathon Dataset"
```

Use the actual local paths (including any different drive letter or spelling). The app reads `annot/ebird.json`, resolves its image paths, and falls back to unique original frame filenames only when necessary. It refuses ambiguous filename matches. Open http://127.0.0.1:8765 if the browser does not open automatically.

## Review

- Non-overlapping blocks of exactly 30 consecutive original frame indices, always within one video.
- Invalid, missing, duplicate or unresolvable frames break continuity. Four valid coordinates are required, including valid occluded points. Short remainders are excluded.
- Inspect every frame spatially and temporally using playback or frame stepping. Annotation overlays show original keypoints, visibility and bounding box; they never modify the annotations.
- Accept/reject an entire block. Optional rejection reason. All 30 frames must have been displayed with annotations on before accepting in the UI. Decisions save immediately; undo or change a decision by selecting the reviewed filter.
- Keyboard shortcuts: Space, left/right, up/down, A, R. Playback FPS is a review speed, not original video FPS.
- Export accepted clips at any point. Adjacent accepted blocks from the same video merge; rejected, pending and missing intervals separate runs. Each export is a new immutable snapshot, not an overwrite.

## Output

Default `video_review/decisions.json` contains persistent review decisions. Use `--state` to choose another file; changes to annotations or candidate identities require a new state file.

Each export is under `video_review/accepted/evaluation_<timestamp>/` (or `--output`):

```text
manifest.json
review_decisions.json
<source-id>_<start>_<end>/
    frames/
        <original frame names>.jpg
    annot/
        <source-id>_<start>_<end>.json
    manifest.json
```

Annotation values and original image identifiers are preserved; the manifest maps original frame indices to exported image locations. Original image files are copied without recompression. The export deliberately does not invent FPS or construct an MP4. Before video-model evaluation, resolve each original video's FPS from its original media or extraction metadata, check training/test source-video independence, and convert each accepted run into the existing evaluation manifest format. Do not treat 30 review frames as 30 seconds.

## Tests

```bash
python -m unittest annotatiathon_review.test_review -v
```

## Fast review and movement stratification

The default view uses a fixed head crop covering the whole 30-frame block. Switch to bird or full-frame view, drag to pan, or use the slider/mouse wheel to zoom further. Cropping is for display only, and the original frame and coordinates are preserved. Press Z to switch head/full view. All landmarks must be inside the displayed region for a frame to count as viewed. Autoplay runs at a configurable review rate (default 15 fps); this is not the original video frame rate.

Slow, moderate and fast categories are dataset-relative tertiles of the 75th percentile of per-transition median visible-landmark displacement divided by the median maximum bounding-box dimension. At least two landmarks must be visible in both frames of a transition; fewer than 15 eligible transitions gives unknown. Ties are kept together. The ranking is apparent motion per extracted frame, not physical speed: camera movement, annotation jumps and differing frame rates/sampling intervals can affect it. Do not automatically accept or reject by category. The exported manifest records the score/category for each reviewed block.

Diverse sources first prioritizes species with fewer reviewed blocks, then videos with fewer accepted and reviewed blocks. With Extend accepted clips enabled, the next contiguous pending block in the current filtered queue is preferred until the accepted run reaches 90 frames; longer runs remain allowed. Switch to consecutive source order if needed. S skips without making a decision. A/R saves and advances within the active filters. For a first balanced evaluation set, review a fixed quota of independent source videos in each category and then expand adjacent accepted runs; record all rejections and never choose clips by the evaluated models' performance. Inspect boundaries between merged blocks as well as within each block.
