import unittest

from .motion import classify_motion, motion_metrics
from .test_review import row


def clip(step, visible=True):
    frames = []
    for i in range(30):
        r = row(i)
        r["joints"] = [[x + i*step, y] for x,y in r["joints"]]
        if not visible:
            r["joints_vis"] = [0,0,0,1]
        frames.append({"row": r})
    return {"frames": frames}


class MotionTests(unittest.TestCase):
    def test_motion_categories_are_relative(self):
        clips = [clip(s) for s in (0, 1, 2, 3, 4, 5)]
        stats = classify_motion(clips)
        self.assertEqual(stats["counts"], {"slow": 2, "moderate": 2, "fast": 2})
        self.assertEqual(clips[0]["motion"]["score"], 0)

    def test_unobservable_motion_is_unknown(self):
        self.assertIsNone(motion_metrics(clip(1, False))["score"])

    def test_tied_motion_remains_together(self):
        clips = [clip(0),clip(0),clip(0)]
        self.assertEqual(classify_motion(clips)["counts"], {"moderate":3})

    def test_annotation_spike_is_recorded_separately(self):
        c = clip(0)
        c["frames"][14]["row"]["joints"][0][0] += 100
        m = motion_metrics(c)
        self.assertEqual(m["score"], 0)
        self.assertGreater(m["peak"], 0.9)


if __name__ == "__main__":
    unittest.main()
