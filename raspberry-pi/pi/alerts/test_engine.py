"""Tests for the observe() engine in alerts.py. Run on any machine: python3 -I test_engine.py"""
import importlib.util
import os
import unittest

os.environ.setdefault("NTFY_TOPIC", "test")
spec = importlib.util.spec_from_file_location("alerts", os.path.join(os.path.dirname(__file__), "alerts.py"))
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)


class Engine(unittest.TestCase):
    def setUp(self):
        self.t = [1000.0]
        self.sent = []
        a.now = lambda: self.t[0]
        a.notify = lambda title, msg, prio=3, tags=None, cat="pi", icon=None: self.sent.append(title)
        a.STATE["p"] = {}

    def step(self, seconds, bad, key="k"):
        self.t[0] += seconds
        a.observe(key, bad, "X down", "m", 3, after=120)

    def test_waits_for_the_delay_then_notifies_once(self):
        self.step(0, True)
        self.step(100, True)
        self.assertEqual(self.sent, [])
        self.step(30, True)
        self.assertEqual(self.sent, ["X down"])
        self.step(600, True)
        self.assertEqual(self.sent, ["X down"])          # no repeat while it stays bad

    def test_resolved_message_after_recovery(self):
        self.step(0, True)
        self.step(130, True)
        self.step(60, False)
        self.assertEqual(self.sent, ["X down", "Resolved: X down"])
        self.step(60, False)
        self.assertEqual(len(self.sent), 2)

    def test_short_blip_is_silent(self):
        self.step(0, True)
        self.step(60, False)
        self.assertEqual(self.sent, [])

    def test_a_new_problem_after_recovery_notifies_again(self):
        self.step(0, True)
        self.step(130, True)
        self.step(10, False)
        self.step(10, True)
        self.step(130, True)
        self.assertEqual(self.sent, ["X down", "Resolved: X down", "X down"])

    def test_topic_category_of_a_condition(self):
        self.assertEqual(a.category("internet"), "network")
        self.assertEqual(a.category("svc:Pi-hole DNS"), "network")
        self.assertEqual(a.category("backup_age"), "backup")
        self.assertEqual(a.category("mem"), "pi")
        self.assertEqual(a.category("svc:Beszel"), "pi")

    def test_icons(self):
        self.assertEqual(a.icon_for("svc:Beszel", "x"), "services")
        self.assertEqual(a.icon_for("svc:Pi-hole DNS", "x"), "pihole")
        self.assertEqual(a.icon_for("temp", "x"), "health")
        self.assertEqual(a.icon_for(None, "Undervoltage event"), "power")
        self.assertEqual(a.icon_for(None, "Pi-hole: update"), "pihole")
        self.assertEqual(a.icon_for(None, "Pi rebooted"), "health")


class Tailnet(unittest.TestCase):
    def setUp(self):
        a.FOCUS_LAPTOP_IPS[:] = ["100.71.0.1"]
        a.FOCUS_KNOWN[:] = ["100.83.0.2"]

    def test_only_unknown_recent_tailnet_addresses(self):
        last = {"100.71.0.1": 500, "100.83.0.2": 500, "100.90.0.3": 500, "100.91.0.4": 10,
                "192.168.0.5": 500, "ip-x": 500, "100.200.0.6": 500}
        # 100.200.x is outside 100.64.0.0/10; 100.91.0.4 is too old
        self.assertEqual(a.new_tailnet_clients(last, since=100), ["100.90.0.3"])

    def test_is_tailnet(self):
        self.assertTrue(a.is_tailnet("100.64.0.1"))
        self.assertTrue(a.is_tailnet("100.127.255.255"))
        self.assertFalse(a.is_tailnet("100.128.0.1"))
        self.assertFalse(a.is_tailnet("not an ip"))


if __name__ == "__main__":
    unittest.main()
