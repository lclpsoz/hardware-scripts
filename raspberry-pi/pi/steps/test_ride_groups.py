#!/usr/bin/env python3
"""Tests for ride grouping (Light mode). Run: python3 -I test_ride_groups.py  (from this folder)"""
import importlib.util
import os
import sys
import tempfile
import unittest

os.environ["DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("steps", os.path.join(os.path.dirname(os.path.abspath(__file__)), "steps.py"))
st = importlib.util.module_from_spec(spec)
spec.loader.exec_module(st)

H = 3600


def ride(i, start_h, dur_h, steps):
    return {"id": f"{i:012x}", "start": start_h * H, "end": (start_h + dur_h) * H, "steps": steps, "dist_m": steps * 2, "mins": []}


class Groups(unittest.TestCase):
    def setUp(self):
        st.SET["ride_group_gap_min"] = 60
        st.rides[:] = []

    def test_close_rides_are_one_activity(self):
        st.rides[:] = [ride(1, 10, 1, 2000), ride(2, 11.5, 1, 2500)]       # 30 min gap
        g = st.ride_groups()
        self.assertEqual(len(g), 1)
        self.assertEqual((g[0]["steps"], g[0]["n"], g[0]["end"], g[0]["ride"]), (4500, 2, int(12.5 * H), ride(2, 0, 0, 0)["id"]))
        w = st.light_windows()
        self.assertEqual(len(w), 1)
        self.assertEqual(w[0][1] - w[0][0], 24 * H)                        # 4500 steps reaches the 3000 tier, neither ride alone did 24 h

    def test_far_rides_stay_separate(self):
        st.rides[:] = [ride(1, 10, 1, 2000), ride(2, 14, 1, 2500)]
        self.assertEqual(len(st.ride_groups()), 2)

    def test_chain_and_overlap(self):
        st.rides[:] = [ride(1, 10, 1, 500), ride(2, 11.9, 1, 500), ride(3, 12.8, 1, 500)]
        g = st.ride_groups()
        self.assertEqual((len(g), g[0]["steps"], g[0]["n"]), (1, 1500, 3))

    def test_off(self):
        st.SET["ride_group_gap_min"] = 0
        st.rides[:] = [ride(1, 10, 1, 500), ride(2, 11, 1, 500)]
        self.assertEqual(len(st.ride_groups()), 2)

    def test_rides_list_untouched(self):
        st.rides[:] = [ride(1, 10, 1, 500), ride(2, 11, 1, 500)]
        st.ride_groups()
        self.assertEqual([r["steps"] for r in st.rides], [500, 500])

    def test_light_info(self):
        st.rides[:] = [ride(1, 10, 1, 700), ride(2, 11.5, 1, 700)]          # 1400 together: 12 h, 700 alone: none
        li = st.light_info(13 * H)
        self.assertEqual((li["steps"], li["hours"], li["rides"]), (1400, 12, 2))
        self.assertIsNone(st.light_info(30 * H))


    def test_late_upload_joins_the_group(self):
        """A ride uploaded later (40 min after the first, which was already counted) is folded in: groups are rebuilt from
        every stored ride at each check, so the Light mode of the first ride is recomputed with both, not doubled."""
        st.rides[:] = [ride(1, 10, 1, 700)]
        self.assertIsNone(st.light_info(11.5 * H))                         # alone: 700 steps, no Light mode
        st.rides[:] = sorted(st.rides + [ride(2, 11.67, 1, 700)], key=lambda x: x["start"])   # second starts 40 min after the first ended
        li = st.light_info(13 * H)
        self.assertEqual((li["steps"], li["hours"], li["rides"]), (1400, 12, 2))
        self.assertEqual(len(st.light_windows()), 1)                       # one window, not two
        self.assertEqual(li["until"], int(12.67 * H) + 12 * H)             # from the later end
        self.assertEqual(len(st.rides), 2)                                 # still two rides in the list


if __name__ == "__main__":
    unittest.main()
