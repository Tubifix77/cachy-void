"""Unit tests for the post-boot health daemon (architecture.md §8.7).

The watchdog loop, the three-strike active rollback, the confirm-layer decision
tree, and the WSL/degraded flight path are all exercised with mocked time,
battery results, state store, and rollback — no sleeping, no hardware, no init.
"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from engine import health as _health
from engine.health_daemon import _ported_from_pkgver
from engine.grub import KernelStateStore, default_state
from engine.health_daemon import HealthDaemon, DaemonConfig, DEGRADED, HEALTHY, TRIPPED


def report(ok: bool) -> _health.HealthReport:
    return _health.HealthReport({"H1": ok, "H2": True})


class FakeChecker:
    """Returns a scripted sequence of battery reports (last one repeats)."""

    def __init__(self, reports):
        self._reports = list(reports)
        self.calls = 0

    def battery(self, services, require_network):
        i = min(self.calls, len(self._reports) - 1)
        self.calls += 1
        return self._reports[i]


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def advance(self, dt):
        self.t += dt


def _store(tmp, **overrides):
    p = Path(tmp) / "kernel-state.json"
    st = default_state(base_series="6.12", ported_version="6.12.34_1")
    st.update(overrides)
    store = KernelStateStore(p)
    store.save(st)
    return store


def _daemon(tmp, checker, *, rollback=None, degraded=False,
            cfg=None, uname="6.12.35_1", boot_id="B",
            active_rollback=True, promote_grub=None, **store_overrides):
    clock = FakeClock()
    return HealthDaemon(
        checker=checker,
        state_store=_store(tmp, **store_overrides),
        rollback=rollback or mock.Mock(return_value=0),
        config=cfg or DaemonConfig(trip_after=3, interval_s=0, promote_after_s=0,
                                   settle_s=3, retry_s=1),
        services=["dbus"],
        out=lambda *a: None,
        sleep=clock.advance,
        clock=clock.now,
        uname=lambda: uname,
        boot_id=lambda: boot_id,
        degraded=lambda: degraded,
        active_rollback=active_rollback,
        promote_grub=promote_grub,
    )


class WatchdogTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_three_consecutive_failures_trip_rollback(self):
        rb = mock.Mock(return_value=0)
        d = _daemon(self.tmp, FakeChecker([report(False)]), rollback=rb,
                    state="STAGED",
                    candidate={"pkgver": "6.12.103_1",
                               "kver": "6.12.103_1-cachy"})
        outcome = d.run_loop(max_ticks=10)
        self.assertEqual(outcome, TRIPPED)
        rb.assert_called_once_with()                     # fired exactly once
        state = d.state_store.load()
        self.assertEqual(state["state"], _health.UNHEALTHY)
        self.assertEqual(state["health"]["consecutive_failures"], 3)

    def test_trips_only_after_consecutive_not_cumulative(self):
        rb = mock.Mock(return_value=0)
        # fail, fail, PASS (reset), fail, fail, fail -> trips on the 6th tick
        seq = [report(False), report(False), report(True),
               report(False), report(False), report(False)]
        d = _daemon(self.tmp, FakeChecker(seq), rollback=rb,
                    state="STAGED",
                    candidate={"pkgver": "6.12.103_1",
                               "kver": "6.12.103_1-cachy"})
        self.assertEqual(d.run_loop(max_ticks=10), TRIPPED)
        rb.assert_called_once()
        self.assertEqual(d.checker.calls, 6)

    def test_no_candidate_means_a_health_warning_not_a_kernel_verdict(self):
        """The bug this guard exists for, reproduced from the real log.

        A laptop's WiFi drops for 90 seconds on an ordinary day: three
        consecutive H4 failures with nothing staged. That must NOT be recorded
        as a failed kernel candidate, because §8.8 lists CANDIDATE_UNHEALTHY
        only as a transition out of STAGED/CONFIRMING, and landing there
        freezes the kernel path (§8 preamble) over a dropped network.
        """
        rb = mock.Mock(return_value=0)
        d = _daemon(self.tmp, FakeChecker([report(False)]), rollback=rb,
                    state="TRACKING", candidate=None)
        outcome = d.run_loop(max_ticks=10)
        self.assertEqual(outcome, HEALTHY)         # keeps watching, never exits
        rb.assert_not_called()                     # and never drives the bootloader
        self.assertEqual(d.state_store.load()["state"], "TRACKING")

    def test_the_warning_is_said_once_per_episode_not_every_tick(self):
        # Resetting the counter is what stops a flapping laptop from filling
        # the log with the same warning every 30 seconds.
        lines = []
        d = _daemon(self.tmp, FakeChecker([report(False)]),
                    state="TRACKING", candidate=None)
        d.out = lines.append
        d.run_loop(max_ticks=9)                    # 9 ticks, trip_after=3
        warnings = [l for l in lines if l.startswith("health warning:")]
        self.assertEqual(len(warnings), 3)         # once per run of three
        self.assertIn("NOT a kernel verdict", warnings[0])

    def test_a_stale_staged_state_without_a_candidate_still_does_not_trip(self):
        # The wreckage the old bug left behind: state says STAGED/UNHEALTHY but
        # candidate is null. Both halves of the guard are needed.
        rb = mock.Mock(return_value=0)
        d = _daemon(self.tmp, FakeChecker([report(False)]), rollback=rb,
                    state="STAGED", candidate=None)
        self.assertEqual(d.run_loop(max_ticks=10), HEALTHY)
        rb.assert_not_called()

    def test_health_telemetry_is_still_recorded_while_warning(self):
        # The warning path must not cost the telemetry: the health block is
        # what a user reads afterwards to see the machine was actually fine.
        d = _daemon(self.tmp, FakeChecker([report(False)]),
                    state="TRACKING", candidate=None)
        d.run_loop(max_ticks=4)
        health = d.state_store.load()["health"]
        self.assertFalse(health["ok"])
        self.assertTrue(health["checks"])          # the per-check detail survives
        self.assertGreaterEqual(health["consecutive_failures"], 1)

    def test_all_healthy_never_trips(self):
        rb = mock.Mock(return_value=0)
        d = _daemon(self.tmp, FakeChecker([report(True)]), rollback=rb)
        self.assertEqual(d.run_loop(max_ticks=5), HEALTHY)
        rb.assert_not_called()
        self.assertEqual(d.state_store.load()["health"]["consecutive_failures"], 0)

    def test_telemetry_written_each_tick(self):
        d = _daemon(self.tmp, FakeChecker([report(True)]))
        d.run_loop(max_ticks=2)
        health = d.state_store.load()["health"]
        self.assertTrue(health["ok"])
        self.assertIn("ts", health)
        self.assertIn("H1", health["checks"])


class DegradedModeTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_wsl_degraded_logs_and_exits_clean(self):
        rb = mock.Mock()
        logs = []
        d = _daemon(self.tmp, FakeChecker([report(False)]), rollback=rb,
                    degraded=True)
        d.out = lambda *a: logs.append(" ".join(str(x) for x in a))
        outcome = d.run_loop()          # no max_ticks: must still return promptly
        self.assertEqual(outcome, DEGRADED)
        rb.assert_not_called()          # zero destructive actions
        self.assertTrue(any("no supervisor" in m for m in logs))

    def test_degraded_path_raises_nothing(self):
        # Even with a checker that would fail, degraded mode must be exception-free.
        d = _daemon(self.tmp, FakeChecker([report(False)]), degraded=True)
        try:
            d.run_loop()
        except Exception as exc:  # noqa: BLE001
            self.fail(f"degraded path raised {exc!r}")


class ConfirmLayerTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_noop_when_nothing_staged(self):
        d = _daemon(self.tmp, FakeChecker([report(True)]), state="TRACKING")
        self.assertEqual(d.confirm_boot(), _health.NOOP)

    def test_promote_on_healthy_candidate_boot(self):
        promoted = []
        d = _daemon(self.tmp, FakeChecker([report(True)]),
                    uname="6.12.35_1",
                    state="STAGED",
                    candidate={"pkgver": "linux-cachy-6.12.35_1",
                               "kver": "6.12.35_1"},
                    staged_boot_id="B",
                    grub={"candidate_ref": "ref-35"})
        decision = d.confirm_boot(on_promote=lambda: promoted.append(True))
        self.assertEqual(decision, _health.PROMOTE)
        self.assertEqual(promoted, [True])
        state = d.state_store.load()
        self.assertEqual(state["state"], "TRACKING")
        self.assertEqual(state["known_good"]["kver"], "6.12.35_1")
        # BARE version, not the name-prefixed pkgver. This assertion used to
        # demand "linux-cachy-6.12.35_1" -- it encoded the bug rather than
        # the requirement, and so the promote path shipped writing a value
        # §8.2 would later hand to vercmp against a bare template version.
        # Do not "restore" the prefix; see _ported_from_pkgver.
        self.assertEqual(state["ported_version"], "6.12.35_1")

    def test_unhealthy_candidate_is_passive_rollback(self):
        promoted = []
        d = _daemon(self.tmp, FakeChecker([report(False)]),
                    uname="6.12.35_1",
                    state="STAGED",
                    candidate={"pkgver": "linux-cachy-6.12.35_1",
                               "kver": "6.12.35_1"},
                    staged_boot_id="B")
        decision = d.confirm_boot(on_promote=lambda: promoted.append(True))
        self.assertEqual(decision, _health.UNHEALTHY)
        self.assertEqual(promoted, [])                      # never promoted
        self.assertEqual(d.state_store.load()["state"], _health.UNHEALTHY)

    def test_rolled_back_when_booted_elsewhere(self):
        d = _daemon(self.tmp, FakeChecker([report(True)]),
                    uname="6.12.34_1",                      # not the candidate
                    state="STAGED",
                    candidate={"pkgver": "linux-cachy-6.12.35_1",
                               "kver": "6.12.35_1"},
                    staged_boot_id="B", boot_id="C")        # different boot
        self.assertEqual(d.confirm_boot(), _health.ROLLED_BACK)
        self.assertEqual(d.state_store.load()["state"], _health.ROLLED_BACK)


class ExternalModeTests(unittest.TestCase):
    """§8.6 `external` (foreign bootloader): bookkeeping promotion works, the
    watchdog never fires active rollback (first real-hardware finding)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_promotes_bookkeeping_when_promote_grub_returns_none(self):
        # grub.promote() returns None under external — that is SUCCESS
        # (nothing of ours to write), and the state must still advance.
        d = _daemon(self.tmp, FakeChecker([report(True)]),
                    uname="6.12.103_1-cachy",
                    promote_grub=lambda kver: None,
                    state="STAGED",
                    candidate={"pkgver": "6.12.103_1",
                               "kver": "6.12.103_1-cachy"},
                    staged_boot_id="B",
                    grub={"mode": "external", "candidate_ref": None})
        self.assertEqual(d.confirm_boot(), _health.PROMOTE)
        state = d.state_store.load()
        self.assertEqual(state["state"], "TRACKING")
        self.assertEqual(state["ported_version"], "6.12.103_1")
        self.assertEqual(state["known_good"]["kver"], "6.12.103_1-cachy")
        self.assertIsNone(state["candidate"])

    def test_promotion_records_the_kernel_it_replaced_as_previous_good(self):
        """The replaced known-good kernel is the last one that worked -- the
        way back the CLI's kernel prune must keep."""
        d = _daemon(self.tmp, FakeChecker([report(True)]),
                    uname="6.12.103_1-cachy",
                    promote_grub=lambda kver: None,
                    state="STAGED",
                    candidate={"pkgver": "6.12.103_1",
                               "kver": "6.12.103_1-cachy"},
                    known_good={"kver": "6.12.95_1-cachy", "grub_ref": None},
                    staged_boot_id="B",
                    grub={"mode": "external", "candidate_ref": None})
        self.assertEqual(d.confirm_boot(), _health.PROMOTE)
        state = d.state_store.load()
        self.assertEqual(state["known_good"]["kver"], "6.12.103_1-cachy")
        self.assertEqual(state["previous_good"], "6.12.95_1-cachy")

    def test_failed_physical_promotion_leaves_confirming_for_retry(self):
        # A grub write failure must NOT advance the bookkeeping: the default
        # still points at known-good (safe) and the next boot retries.
        def boom(kver):
            raise RuntimeError("grub-set-default failed")
        d = _daemon(self.tmp, FakeChecker([report(True)]),
                    uname="6.12.103_1-cachy",
                    promote_grub=boom,
                    state="STAGED",
                    candidate={"pkgver": "6.12.103_1",
                               "kver": "6.12.103_1-cachy"},
                    staged_boot_id="B")
        self.assertEqual(d.confirm_boot(), _health.PROMOTE)   # decision stands
        state = d.state_store.load()
        self.assertEqual(state["state"], "CONFIRMING")        # not advanced
        self.assertEqual(state["ported_version"], "6.12.34_1")

    def test_trip_without_active_rollback_records_and_tells(self):
        rollback = mock.Mock(return_value=0)
        d = _daemon(self.tmp, FakeChecker([report(False)]),
                    rollback=rollback, active_rollback=False,
                    state="STAGED",
                    candidate={"pkgver": "6.12.103_1",
                               "kver": "6.12.103_1-cachy"})
        outcome = d.run_loop(max_ticks=10)
        self.assertEqual(outcome, TRIPPED)
        rollback.assert_not_called()                          # never drives grub
        self.assertEqual(d.state_store.load()["state"], _health.UNHEALTHY)


class WiringTests(unittest.TestCase):
    """The CLI factory must fire the real cmd_rollback on a trip (§8.7)."""

    def test_build_health_daemon_wires_cmd_rollback(self):
        import cachy_void_update as cli
        cfg = cli.Config(void_packages=Path("/vp"),
                         state_dir=Path(tempfile.mkdtemp()))
        with mock.patch.object(cli, "cmd_rollback", return_value=0) as m:
            daemon = cli.build_health_daemon(cfg, out=lambda *a: None)
            rc = daemon.rollback()                          # simulate a trip
        self.assertEqual(rc, 0)
        m.assert_called_once()
        self.assertIs(m.call_args.args[0], cfg)             # correct config passed

    def test_daemon_entrypoint_runs_confirm_before_loop(self):
        # The confirm layer must be reachable from the PRODUCTION entrypoint,
        # not only a --once flag nothing invokes (real-hardware finding: a
        # healthy candidate boot was never promoted).
        import cachy_void_update as cli
        calls = []
        fake = mock.Mock()
        fake.confirm_boot = lambda **kw: calls.append("confirm") or _health.NOOP
        fake.run_loop = lambda: calls.append("loop") or "HEALTHY"
        cfg = cli.Config(void_packages=Path("/vp"),
                         state_dir=Path(tempfile.mkdtemp()))
        with mock.patch.object(cli, "build_health_daemon", return_value=fake):
            rc = cli.main(["--health-daemon"], config=cfg, out=lambda *a: None)
        self.assertEqual(rc, cli.EXIT_OK)
        self.assertEqual(calls, ["confirm", "loop"])



class PortedVersionShapeTests(unittest.TestCase):
    """``ported_version`` is a bare ``<version>_<revision>``, always.

    §8.2 compares it with ``vercmp`` against the upstream template's version.
    A name-prefixed value there is not a crash — it is a silently meaningless
    comparison, in the one field that decides whether a new kernel is noticed
    at all. Found on the testbed the first time the promote path ran after the
    2026-09 fixes: it had written ``linux-cachy-6.12.108_1``.
    """

    def test_a_pkgver_is_reduced_to_its_version(self):
        self.assertEqual(
            _ported_from_pkgver("linux-cachy-6.12.108_1"),
            "6.12.108_1")

    def test_a_hyphenated_pkgname_still_splits_on_the_last_hyphen(self):
        self.assertEqual(
            _ported_from_pkgver("linux6.12-headers-6.12.108_1"),
            "6.12.108_1")

    def test_an_already_bare_version_passes_through(self):
        self.assertEqual(_ported_from_pkgver("6.12.108_1"),
                         "6.12.108_1")

    def test_junk_is_dropped_rather_than_stored(self):
        # Storing something unvouched-for here poisons every later comparison,
        # so an unparseable value leaves the field alone (the caller skips it).
        for bad in ("", "   ", "no-revision-here", "linux-cachy"):
            self.assertEqual(_ported_from_pkgver(bad), "")


class TelemetryWarningRateLimitTests(unittest.TestCase):
    """One warning per episode, not one per 30-second tick.

    Measured on the testbed: 817 identical 'could not persist health
    telemetry' lines while the disk was full. 817 x the 30s interval is ~6.8
    hours, which is exactly how long it stayed full -- so the loop was pacing
    itself correctly and the daemon was simply saying the same thing 817
    times. They all share one log timestamp because svlogd could not write to
    the full disk either: the pipe buffered and it stamped the whole backlog
    the moment space returned, which made it look like a hot loop. It was not.

    Still worth fixing: a daemon whose answer to a full disk is hundreds of
    identical log lines is making a full disk worse, and copies 2..817 say
    nothing the first did not.
    """

    class _Store:
        """A state store that can be told to fail on save."""

        def __init__(self):
            self.err = None
            self.saved = 0

        def load(self):
            return {}

        def save(self, state):
            if self.err:
                raise OSError(self.err[0], self.err[1])
            self.saved += 1

    def _daemon(self, store, out):
        class _Chk:
            def battery(self, services, require_network):
                return _health.HealthReport({})

        return HealthDaemon(checker=_Chk(), state_store=store,
                            rollback=lambda: 0, out=out,
                            sleep=lambda _s: None, clock=lambda: 0.0,
                            degraded=lambda: False)

    def test_a_persistent_failure_is_reported_once(self):
        store = self._Store()
        store.err = (28, "No space left on device")
        lines = []
        d = self._daemon(store, lines.append)
        rep = _health.HealthReport({})
        for _ in range(50):
            d._record(rep, 0)
        said = [l for l in lines if "could not persist" in l]
        self.assertEqual(len(said), 1, lines)
        self.assertTrue(any("suppressed" in l for l in lines), lines)

    def test_a_changed_error_is_reported_again(self):
        # A different failure is new information: permission denied after a
        # disk-full episode means someone should look at something else.
        store = self._Store()
        store.err = (28, "No space left on device")
        lines = []
        d = self._daemon(store, lines.append)
        rep = _health.HealthReport({})
        d._record(rep, 0)
        store.err = (13, "Permission denied")
        d._record(rep, 0)
        said = [l for l in lines if "could not persist" in l]
        self.assertEqual(len(said), 2, lines)
        self.assertIn("Permission denied", said[1])

    def test_recovery_gets_exactly_one_line(self):
        # Otherwise silence leaves a reader unable to tell 'fixed' from
        # 'still broken but no longer complaining'.
        store = self._Store()
        store.err = (28, "No space left on device")
        lines = []
        d = self._daemon(store, lines.append)
        rep = _health.HealthReport({})
        d._record(rep, 0)
        store.err = None
        d._record(rep, 0)
        d._record(rep, 0)
        back = [l for l in lines if "writable again" in l]
        self.assertEqual(len(back), 1, lines)

    def test_a_healthy_box_logs_nothing_at_all(self):
        store = self._Store()
        lines = []
        d = self._daemon(store, lines.append)
        rep = _health.HealthReport({})
        for _ in range(5):
            d._record(rep, 0)
        self.assertEqual(lines, [])
        self.assertEqual(store.saved, 5)

if __name__ == "__main__":
    unittest.main()
