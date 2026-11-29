"""The update removes our superseded kernels, keeping the way back.

Owner's rule (2026-11-29): if the newest kernel black-screens you go back to
the one that worked before it, never further -- so the running (proven)
kernel and that one stay, and every older Cachy-Void kernel goes, with its
DKMS builds. Before this the pile grew by one kernel per upstream bump.
"""
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cachy_void_update as cli

ROOT = Path(__file__).resolve().parents[2]


def cp(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def _key(v):
    ver, _, rev = v.partition("_")
    return (tuple(int(x) for x in ver.split(".")), int(rev or 0))


def vercmp(a, b):
    return (_key(a) > _key(b)) - (_key(a) < _key(b))


class Sink:
    def __init__(self): self.lines = []
    def __call__(self, *a): self.lines.append(" ".join(str(x) for x in a))
    def text(self): return "\n".join(self.lines)


# The testbed on 2026-11-29: running 6.12.119 (package-owned, so vkpurge does
# not list it), five older Cachy kernels and the 6.12.116 way back.
LISTED = ["6.12.95_1-cachy", "6.12.103_1-cachy", "6.12.108_1-cachy",
          "6.12.111_1-cachy", "6.12.114_1-cachy", "6.12.116_1-cachy"]


class Box:
    """A fake machine: kernel state file, `vkpurge`, `xbps-uhelper cmpver`."""

    def __init__(self, *, state="TRACKING", known_good="6.12.119_1-cachy",
                 previous_good=None, listed=LISTED, rm_rc=0):
        self.tmp = Path(tempfile.mkdtemp())
        self.config = cli.Config(void_packages=Path("/vp"), targets=[],
                                 blacklist=[], state_dir=self.tmp,
                                 log_root=self.tmp / "log")
        st = {"state": state, "candidate": None,
              "known_good": {"kver": known_good} if known_good else None}
        if previous_good:
            st["previous_good"] = previous_good
        self.config.kernel_state_path.parent.mkdir(parents=True)
        self.config.kernel_state_path.write_text(json.dumps(st))
        self.listed = list(listed)
        self.rm_rc = rm_rc
        self.calls = []

    def run(self, args):
        a = list(args)
        self.calls.append(a)
        if a[:2] == ["vkpurge", "list"]:
            return cp(0, "\n".join(self.listed + ["current"]) + "\n")
        if a[:2] == ["xbps-uhelper", "cmpver"]:
            r = vercmp(a[2], a[3])
            return cp({0: 0, 1: 1, -1: 255}[r])
        if a[:4] == ["sudo", "-n", "vkpurge", "rm"]:
            return cp(self.rm_rc)
        return cp(0, "")

    def removed(self):
        return [c[4] for c in self.calls if c[:4] == ["sudo", "-n", "vkpurge", "rm"]]


def _running(kver):
    return mock.patch.object(cli.os, "uname",
                             return_value=mock.Mock(release=kver))


class SpareTests(unittest.TestCase):

    def test_recorded_previous_good_is_the_way_back(self):
        self.assertEqual(cli.kernel_spare(LISTED, known_good="6.12.119_1-cachy",
                                          previous_good="6.12.108_1-cachy",
                                          vercmp=vercmp), "6.12.108_1-cachy")

    def test_without_a_record_the_newest_older_kernel_stands_in(self):
        self.assertEqual(cli.kernel_spare(LISTED, known_good="6.12.119_1-cachy",
                                          vercmp=vercmp), "6.12.116_1-cachy")

    def test_a_newer_leftover_is_never_the_way_back(self):
        """A candidate that failed its trial is newer than known-good and
        is not somewhere to go back to."""
        self.assertEqual(cli.kernel_spare(
            ["6.12.110_1-cachy", "6.12.120_1-cachy"],
            known_good="6.12.116_1-cachy", vercmp=vercmp), "6.12.110_1-cachy")

    def test_numeric_not_lexical_order(self):
        # "6.12.95" sorts after "6.12.116" as text
        self.assertEqual(cli.kernel_spare(
            ["6.12.95_1-cachy", "6.12.116_1-cachy"],
            known_good="6.12.119_1-cachy", vercmp=vercmp), "6.12.116_1-cachy")


class PruneTests(unittest.TestCase):

    def test_removes_everything_older_than_the_way_back(self):
        box = Box()
        out = Sink()
        with _running("6.12.119_1-cachy"):
            got = cli.prune_superseded_kernels(box.config, out=out, run=box.run)
        want = LISTED[:-1]
        self.assertEqual(got, want)
        self.assertEqual(box.removed(), want)
        self.assertIn("keeping 6.12.119_1-cachy and 6.12.116_1-cachy "
                      "(the way back)", out.text())

    def test_recorded_previous_good_is_kept_even_if_not_newest(self):
        box = Box(previous_good="6.12.111_1-cachy")
        with _running("6.12.119_1-cachy"):
            cli.prune_superseded_kernels(box.config, out=Sink(), run=box.run)
        self.assertNotIn("6.12.111_1-cachy", box.removed())
        self.assertIn("6.12.116_1-cachy", box.removed())

    def test_nothing_is_removed_during_a_trial(self):
        for state in ("STAGED", "CONFIRMING", "UNHEALTHY", "ROLLED_BACK",
                      "AWAIT_HUMAN_BUILD"):
            box = Box(state=state)
            with _running("6.12.119_1-cachy"):
                self.assertEqual(cli.prune_superseded_kernels(
                    box.config, out=Sink(), run=box.run), [], state)
            self.assertEqual(box.removed(), [], state)

    def test_nothing_is_removed_when_running_an_older_kernel(self):
        """Someone who booted an older kernel by hand is telling us the newest
        one has a problem; that is not the moment to delete their options."""
        box = Box()
        with _running("6.12.111_1-cachy"):
            cli.prune_superseded_kernels(box.config, out=Sink(), run=box.run)
        self.assertEqual(box.removed(), [])

    def test_nothing_is_removed_without_a_known_good_kernel(self):
        box = Box(known_good=None)
        with _running("6.12.119_1-cachy"):
            cli.prune_superseded_kernels(box.config, out=Sink(), run=box.run)
        self.assertEqual(box.removed(), [])

    def test_only_our_kernels_and_never_a_pattern(self):
        """`vkpurge rm` takes shell patterns; a stock kernel is not ours."""
        box = Box(listed=["6.12.90_1", "6.12.95_1-cachy", "6.12.100_1-cachy",
                          "6.12.*-cachy", "6.18.1_1"])
        with _running("6.12.119_1-cachy"):
            cli.prune_superseded_kernels(box.config, out=Sink(), run=box.run)
        self.assertEqual(box.removed(), ["6.12.95_1-cachy"])

    def test_a_failed_removal_is_reported_and_not_fatal(self):
        box = Box(rm_rc=1)
        out = Sink()
        with _running("6.12.119_1-cachy"):
            got = cli.prune_superseded_kernels(box.config, out=out, run=box.run)
        self.assertEqual(got, [])
        self.assertEqual(len(box.removed()), 5)
        self.assertIn("could not remove 6.12.95_1-cachy", out.text())

    def test_status_inventory_names_what_goes_and_what_stays(self):
        box = Box()
        with _running("6.12.119_1-cachy"):
            roles = {k.kver: k.role for k in
                     cli._kernel_inventory(box.config, box.run)}
        self.assertEqual(roles.pop("6.12.116_1-cachy"), "fallback")
        self.assertEqual(set(roles.values()), {"superseded"})
        self.assertEqual(box.removed(), [], "reading the inventory removes nothing")


class SudoersGrantTests(unittest.TestCase):
    """The grant is the real boundary: it must allow exactly what
    CACHY_KVER allows -- one of our kernels, by exact name, no pattern."""

    def _grant(self):
        text = (ROOT / "system" / "sudoers.d" / "cachy-void").read_text()
        m = re.search(r"/usr/bin/vkpurge (\^rm .*?\$)", text)
        self.assertIsNotNone(m, "vkpurge grant missing")
        return re.compile(m.group(1))

    def test_grant_matches_the_code_and_refuses_patterns(self):
        grant = self._grant()
        self.assertEqual(grant.pattern, "^rm " + cli.CACHY_KVER.pattern[1:])
        self.assertTrue(grant.match("rm 6.12.116_1-cachy"))
        for bad in ("rm all", "rm *", "rm 6.12.*-cachy", "rm 6.12.95_1",
                    "rm 6.12.95_1-cachy 6.12.96_1-cachy", "list"):
            self.assertIsNone(grant.match(bad), bad)


class CommitTests(unittest.TestCase):

    def test_dry_run_never_prunes(self):
        box = Box()
        with _running("6.12.119_1-cachy"), \
                mock.patch.object(cli, "_kernel_synthesis"), \
                mock.patch.object(cli, "build_queue",
                                  side_effect=RuntimeError("stop here")):
            with self.assertRaises(RuntimeError):
                cli.cmd_commit(object(), box.config, assume_yes=True,
                               dry_run=True, out=Sink(), run=box.run)
        self.assertEqual(box.removed(), [])

    def test_a_real_run_prunes_first(self):
        box = Box()
        with _running("6.12.119_1-cachy"), \
                mock.patch.object(cli, "_kernel_synthesis"), \
                mock.patch.object(cli, "build_queue",
                                  side_effect=RuntimeError("stop here")):
            with self.assertRaises(RuntimeError):
                cli.cmd_commit(object(), box.config, assume_yes=True,
                               dry_run=False, out=Sink(), run=box.run)
        self.assertEqual(len(box.removed()), 5)


if __name__ == "__main__":
    unittest.main()
