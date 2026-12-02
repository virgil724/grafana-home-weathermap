import copy, unittest
from devices import assign_slots, update, view

SL = {"a": 3, "b": 2}


def st(mac, name="", idle=0):
    return {"mac": mac, "name": name, "idle": idle}


def step(state, reading, now, grace=20):
    return assign_slots(update(state, reading, now, grace), SL)


class T(unittest.TestCase):
    def test_new_device(self):
        s = step({}, {"a": [st("AA:01", "x")], "b": []}, 0)
        self.assertEqual((s["aa:01"]["ap"], s["aa:01"]["slot"]), ("a", 0))

    def test_roam_moves_at_once(self):
        s = step({}, {"a": [st("1", "x")], "b": []}, 0)
        s = step(s, {"a": [], "b": [st("1", "x")]}, 5)
        self.assertEqual([(d["ap"], d["slot"]) for d in s.values()], [("b", 0)])

    def test_roam_with_stale_entry(self):
        s = step({}, {"a": [st("1")], "b": []}, 0)
        s = step(s, {"a": [st("1", idle=90)], "b": [st("1", idle=1)]}, 5)
        self.assertEqual(s["1"]["ap"], "b")
        s = step(s, {"a": [st("1", idle=1)], "b": [st("1", idle=1)]}, 10)
        self.assertEqual(s["1"]["ap"], "b")  # a tie does not make it jump

    def test_roam_while_old_ap_is_unreadable(self):
        s = step({}, {"a": [st("1")], "b": []}, 0)
        s = step(s, {"a": None, "b": [st("1")]}, 5)
        self.assertEqual(s["1"]["ap"], "b")

    def test_leave_after_grace_only(self):
        s = step({}, {"a": [st("1")], "b": []}, 0)
        gone = {"a": [], "b": []}
        s = step(s, gone, 10)
        self.assertEqual(view(s, gone)[0]["status"], "offline")
        s = step(s, gone, 29)
        self.assertIn("1", s)
        self.assertEqual(step(s, gone, 30), {})

    def test_short_absence_resets_timer_and_keeps_place(self):
        s = step({}, {"a": [st("0"), st("1")], "b": []}, 0)
        s = step(s, {"a": [st("0")], "b": []}, 10)
        s = step(s, {"a": [st("0"), st("1")], "b": []}, 20)
        self.assertEqual((s["1"]["missing_since"], s["1"]["slot"]), (None, 1))

    def test_unreadable_ap_never_removes(self):
        s = step({}, {"a": [st("1")], "b": [st("2")]}, 0)
        for bad in ({"a": None, "b": None}, {}):
            t = step(s, bad, 9999)
            self.assertEqual(set(t), {"1", "2"})
            self.assertEqual({d["status"] for d in view(t, bad)}, {"unknown"})
        # The first good read starts a full grace period.
        t = step(step(s, {"a": None, "b": None}, 9999), {"a": [], "b": []}, 10000)
        self.assertEqual(set(t), {"1", "2"})

    def test_overflow_and_back(self):
        s = step({}, {"a": [st("1"), st("2"), st("3")], "b": []}, 0)
        self.assertEqual([s[m]["slot"] for m in "123"], [0, 1, 2])
        s = step(s, {"a": [st(m) for m in "12345"], "b": []}, 5)
        self.assertEqual([s[m]["slot"] for m in "12345"], [0, 1, None, None, None])
        s = step(s, {"a": [st("2"), st("3")], "b": []}, 10, grace=0)
        self.assertEqual([s[m]["slot"] for m in "23"], [1, 0])

    def test_name(self):
        s = step({}, {"a": [st("aa:bb:cc:dd:ee:01")], "b": []}, 0)
        self.assertEqual(s["aa:bb:cc:dd:ee:01"]["name"], "dd:ee:01")
        s = step(s, {"a": [st("aa:bb:cc:dd:ee:01", "TV")], "b": []}, 1)
        r = {"a": [st("aa:bb:cc:dd:ee:01"), st("aa:bb:cc:dd:ee:02", "TV")], "b": []}
        s = step(s, r, 2)
        self.assertEqual([d["label"] for d in view(s, r)], ["TV ee:01", "TV ee:02"])

    def test_input_not_changed(self):
        s = step({}, {"a": [st("1")], "b": []}, 0)
        before = copy.deepcopy(s)
        update(s, {"a": [], "b": []}, 5, 20)
        self.assertEqual(s, before)


if __name__ == "__main__":
    unittest.main()
