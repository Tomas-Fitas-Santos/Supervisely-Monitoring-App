"""Synthetic tests: verify identity, motion preservation, uncertainty and provenance."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from .refinement import resolve_eyes, refine_tracks, swap_eyes, head_scale, vis
from .refined_data import load_refinement
from .prepare_refinement import continuous_sequences
from .core import atomic_json

BASE = np.array([[30.,20.],[10.,40.],[50.,40.],[30.,60.]])


def make_rows(n=9, step=(0.,0.)):
    return [{"image":f"video_f{i:05}.jpg",
             "joints":(BASE+i*np.array(step)).tolist(),
             "joints_vis":[1,1,1,1],"joints_valid":[1,1,1,1],
             "bbox":[0,0,120,120]} for i in range(n)]


def tracks(rows, step=(0.,0.)):
    """Perfect image motion from the source coordinates, not target annotations."""
    p=np.asarray([r["joints"] for r in rows],float)
    v=np.asarray([vis(r) for r in rows])
    f,b=p[:-1]+np.array(step),p[1:]-np.array(step)
    f[v[:-1]==0]=np.nan
    b[v[1:]==0]=np.nan
    return f,b


class RefinementTests(unittest.TestCase):
    def test_swap_swaps_visibility_without_mutating_original(self):
        row=make_rows()[0]
        row["joints_vis"]=[1,1,0,1]
        old=copy.deepcopy(row)
        swapped=swap_eyes(row)
        self.assertEqual(row,old)
        self.assertEqual(swapped["joints_vis"],[1,0,1,1])
        self.assertEqual(swapped["joints"][1],old["joints"][2])

    def test_bounded_eye_swap_with_image_evidence(self):
        rows=make_rows(step=(1.,0.))
        rows[3]=swap_eyes(rows[3])
        f,b=tracks(rows,(1.,0.))
        corrected,_,_,flags=resolve_eyes(rows,f,b,head_scale(rows))
        self.assertEqual(corrected,make_rows(step=(1.,0.)))
        self.assertIn("eye_labels_swapped",flags[3])

    def test_unanchored_eye_swap_is_not_automatically_fixed(self):
        rows=make_rows()
        for i in range(5,len(rows)):
            rows[i]=swap_eyes(rows[i])
        f,b=tracks(rows)
        corrected,_,_,flags=resolve_eyes(rows,f,b,head_scale(rows))
        self.assertEqual(corrected,rows)
        self.assertTrue(any("eye_identity_ambiguous" in x for x in flags))

    def test_no_flow_no_automatic_eye_swap(self):
        rows=make_rows()
        rows[3]=swap_eyes(rows[3])
        f=b=np.full((8,4,2),np.nan)
        corrected,_,_,_=resolve_eyes(rows,f,b,head_scale(rows))
        self.assertEqual(corrected,rows)

    def test_visible_jitter_is_reduced_with_two_sided_support(self):
        rows=make_rows()
        rows[4]["joints"][0][0]+=2.
        f,b=tracks(rows)
        _,refined,m=refine_tracks(rows,f,b,[(120,120)]*len(rows))
        self.assertLess(refined[4]["joints"][0][0],32.)
        self.assertGreater(refined[4]["joints"][0][0],30.)
        self.assertEqual(m[4]["landmark_status"][0],"visible_image_supported")

    def test_real_translation_is_preserved(self):
        rows=make_rows(step=(4.,1.))
        f,b=tracks(rows,(4.,1.))
        _,refined,_=refine_tracks(rows,f,b,[(200,200)]*len(rows))
        np.testing.assert_allclose([r["joints"] for r in refined],[r["joints"] for r in rows])

    def test_short_bracketed_occlusion_constrained_without_visibility_change(self):
        rows=make_rows(step=(1.,0.))
        for i in range(3,6):
            rows[i]["joints_vis"][1]=0
            rows[i]["joints"][1][1]+=4.
        f,b=tracks(rows,(1.,0.))
        _,refined,m=refine_tracks(rows,f,b,[(120,120)]*len(rows))
        self.assertEqual(refined[4]["joints_vis"][1],0)
        self.assertLess(refined[4]["joints"][1][1],44.)
        self.assertEqual(m[4]["landmark_status"][1],"occluded_inferred")

    def test_unbracketed_occlusion_remains_uncertain(self):
        rows=make_rows()
        for i in range(3):
            rows[i]["joints_vis"][1]=0
        f,b=tracks(rows)
        _,refined,m=refine_tracks(rows,f,b,[(120,120)]*len(rows))
        self.assertEqual(refined[0]["joints"][1],rows[0]["joints"][1])
        self.assertEqual(m[0]["landmark_status"][1],"occluded_uncertain")

    def test_adjacent_blocks_only_merge_within_video(self):
        clips=[{"video_id":"a","start":0,"end":29,"frames":[0]},
               {"video_id":"a","start":30,"end":59,"frames":[1]},
               {"video_id":"a","start":90,"end":119,"frames":[2]},
               {"video_id":"b","start":120,"end":149,"frames":[3]}]
        self.assertEqual(continuous_sequences(clips),[[0,1],[2],[3]])

    def test_loader_refuses_changed_original_or_refined_file(self):
        rows=make_rows()
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            for name in ("ebird.json","ebird_eye_corrected.json"):
                atomic_json(folder/name,rows)
            digest=lambda name:hashlib.sha256((folder/name).read_bytes()).hexdigest()
            atomic_json(folder/"refinement_manifest.json",{
                "raw_annotation_sha256":"raw","row_count":len(rows),
                "refined_sha256":digest("ebird.json"),
                "eye_corrected_sha256":digest("ebird_eye_corrected.json"),
                "processed_frames":0,"frames":{}})
            self.assertIsNotNone(load_refinement(folder,rows,"raw"))
            with self.assertRaises(ValueError):
                load_refinement(folder,rows,"different")
            atomic_json(folder/"ebird.json",[])
            with self.assertRaises(ValueError):
                load_refinement(folder,rows,"raw")


if __name__=="__main__":
    unittest.main()
