"""The closed-lid switch and scripts/lid_test.py. The real switch is never touched here."""

import contextlib
import importlib.util
import io
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from agent_awake import lid, procs

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "lid_test.py"
spec = importlib.util.spec_from_file_location("lid_test_script", SCRIPT)
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)

IOREG = """+-o IOPMrootDomain  <class IOPMrootDomain>
    {
      "AppleClamshellState" = No
      "SleepDisabled" = Yes
      "Supported Features" = {"AdaptiveDimming"=1}
    }
"""


class TestProperties(unittest.TestCase):
    def test_yes_and_no_are_read(self):
        with mock.patch.object(procs, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, IOREG, "")):
            self.assertEqual(lid.power_properties(), {"AppleClamshellState": False, "SleepDisabled": True})

    def test_the_lid_is_read_the_same_without_ioreg(self):
        """Read-only, on the Mac that runs the tests. None on one without a lid."""
        self.assertIs(lid.lid_closed(), lid.power_properties().get("AppleClamshellState"))


class TestDisplays(unittest.TestCase):
    BUILTIN = lid.Display(True, 0x610, 0xA050)
    REAL = lid.Display(False, 0x1234, 0x5678)
    STAND_IN = lid.Display(False, 0x756E6B6E, 0x76697274)  # as a real Mac named it, undocked with the lid shut

    def external(self, *displays):
        """The real calls to CoreGraphics, answered by a pretend one."""

        class CoreGraphics:
            CGDisplayIsBuiltin = mock.Mock(side_effect=lambda i: int(displays[i - 1].builtin))
            CGDisplayVendorNumber = mock.Mock(side_effect=lambda i: displays[i - 1].vendor)
            CGDisplayModelNumber = mock.Mock(side_effect=lambda i: displays[i - 1].model)

            @staticmethod
            def CGGetOnlineDisplayList(size, ids, count):
                ids[: len(displays)] = range(1, len(displays) + 1)
                count._obj.value = len(displays)
                return 0

        with mock.patch.object(lid.ctypes, "CDLL", lambda path: CoreGraphics):
            return lid.external_display_online()

    def test_real_displays(self):
        self.assertIs(self.external(self.BUILTIN), False)
        self.assertIs(self.external(), False)
        self.assertIs(self.external(self.REAL), True)
        self.assertIs(self.external(self.BUILTIN, self.REAL), True)

    def test_the_stand_in_of_a_closed_mac_is_no_display(self):
        self.assertIs(self.external(self.STAND_IN), False)
        self.assertIs(self.external(self.STAND_IN, self.REAL), True)

    def test_a_display_that_only_does_not_say_who_made_it_is_real(self):
        """Taking a real one for the stand-in could put the Mac to sleep under the user's hands."""
        self.assertIs(self.external(self.STAND_IN._replace(model=0x717)), True)
        self.assertIs(self.external(self.STAND_IN._replace(vendor=0x1234)), True)

    def test_not_known(self):
        refusing = mock.Mock()
        refusing.CGGetOnlineDisplayList.return_value = 1000
        for cg in (refusing, None):  # None: macOS without these functions
            with mock.patch.object(lid.ctypes, "CDLL", lambda path, cg=cg: cg):
                self.assertIsNone(lid.external_display_online())

    def test_on_this_mac(self):
        """Read-only."""
        self.assertIn(lid.external_display_online(), (True, False, None))


class FakeMac:
    """Time passes only in sleep(). `plan` lists (seconds until the lid shuts, seconds shut) per round."""

    def __init__(self, plan, sleeps_when_shut):
        self.now = self.asleep = 0.0
        self.switch, self.history = False, []
        self.sleeps_when_shut = sleeps_when_shut
        self.plan = list(plan)
        self.shut_from = self.shut_until = float("inf")

    def next_round(self):
        wait, length = self.plan.pop(0)
        self.shut_from, self.shut_until = self.now + wait, self.now + wait + length

    def closed(self):
        return self.shut_from <= self.now < self.shut_until

    def sleep(self, seconds):
        self.now += seconds
        if self.closed() and self.sleeps_when_shut(self):
            self.asleep += self.shut_until - self.now
            self.now = self.shut_until

    def set_switch(self, on):
        self.history.append(on)
        self.switch = on


class TestScript(unittest.TestCase):
    def run_test(self, mac):
        out = io.StringIO()

        def say(*args, **kwargs):
            text = " ".join(str(a) for a in args)
            if "ROUND" in text and "Shut the lid" in text:
                mac.next_round()
            out.write(text + "\n")

        with contextlib.ExitStack() as stack:
            for target, name, fake in (
                (lid, "stay_awake_when_closed", mac.set_switch),
                (lid, "lid_closed", mac.closed),
                (script, "raw", lambda: mac.now),
                (script, "asleep_clock", lambda: mac.asleep),
                (script.time, "sleep", mac.sleep),
                (script.subprocess, "Popen", mock.Mock()),
                (script.signal, "signal", mock.Mock()),
            ):
                stack.enter_context(mock.patch.object(target, name, fake))
            stack.enter_context(mock.patch("builtins.print", say))
            code = script.test()
        return code, out.getvalue()

    def test_our_own_setting_is_in_the_way(self):
        with (
            mock.patch.object(lid, "power_properties", lambda: {"AppleClamshellState": False}),
            mock.patch.object(lid, "can_connect", lambda: True),
            mock.patch.object(lid, "external_display_online", lambda: False),
            mock.patch.object(script, "on_charger", lambda: True),
            mock.patch.object(script.config, "load", lambda: script.config.Config(closed_lid=True)),
        ):
            self.assertEqual(len(script.obstacles()), 1)
            self.assertIn("closed_lid", script.obstacles()[0])

    def test_a_mac_the_switch_works_on(self):
        mac = FakeMac([(5, 30)] * 3, lambda mac: not mac.switch)
        code, text = self.run_test(mac)
        self.assertEqual((code, text.count("PASS")), (0, 2))
        self.assertEqual(mac.history, [True, True, False])

    def test_a_mac_the_switch_does_nothing_on(self):
        mac = FakeMac([(5, 30)] * 3, lambda mac: True)
        code, text = self.run_test(mac)
        self.assertEqual((code, text.count("FAIL")), (1, 2))
        self.assertFalse(mac.switch)

    def test_nothing_is_changed_when_something_else_keeps_it_awake(self):
        mac = FakeMac([(5, 30)] * 3, lambda mac: False)
        code, text = self.run_test(mac)
        self.assertEqual(code, 2)
        self.assertIn("INCONCLUSIVE", text)
        self.assertEqual(mac.history, [])

    def test_the_switch_is_off_after_giving_up(self):
        mac = FakeMac([(5, 30), (5, 1000)], lambda mac: not mac.switch)
        with self.assertRaises(SystemExit):
            self.run_test(mac)
        self.assertEqual(mac.history, [True, False])


if __name__ == "__main__":
    unittest.main()
