"""Queue ownership, immutable inputs, delivery and assisted boundaries."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import time
import types
import unittest
from unittest.mock import patch

operator = Path(__file__).resolve().parent
if operator.name == "test":
    operator = operator.parent / "main"
spec = importlib.util.spec_from_file_location("polygon", operator / "polygon.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def app_receipt(message, **changes):
    return json.dumps({'messageId': 'fixture-app-message', **{key: message[key] for key in
                      ('notificationId', 'threadId', 'reportSha256')}, **changes})


class Tests(unittest.TestCase):
    def withdrawn_fixture(self):
        self.automatic_submit()
        with self.p.connect() as con:
            con.execute("UPDATE jobs SET status='blocked',note='Withdrawn before launch' WHERE id='test-1'")
            self.p.event(con, 'test-1', 'blocked', 'Withdrawn before launch')
        return self.p.get('test-1')

    def test_outbox_retained_withdrawal_does_not_delay_ready_origin_or_retry(self):
        original = self.withdrawn_fixture()
        self.final_fixture([{'name': 'subject-check', 'result': 'passed'},
                            {'name': 'later-check', 'result': 'passed'}], outcome='passed')
        self.ready('final-fixture')
        with patch.object(self.p, 'pending_retries', return_value=[{'attemptId': 'ready-retry'}]):
            entries = self.p.pending()
        self.assertEqual(entries[0]['orderId'], 'final-fixture')
        self.assertEqual(entries[0]['threadId'], 'thread-1')
        self.assertEqual(entries[1], {'attemptId': 'ready-retry'})
        self.assertEqual(self.p.get('test-1'), original)
        with self.assertRaisesRegex(ValueError, 'notification prohibited'):
            self.p.delivered('test-1', 'Must not invent delivery')
        self.assertEqual(self.p.get('test-1'), original)

    def test_outbox_missing_packet_with_execution_or_report_traces_fails_closed(self):
        self.withdrawn_fixture()
        mutations = [
            ("INSERT INTO attempts VALUES('test-1',1)", "DELETE FROM attempts"),
            ("INSERT INTO platform_attempts VALUES('test-1','{}','hash')", "DELETE FROM platform_attempts"),
            ("INSERT INTO session_members VALUES('test-1','session',0)", "DELETE FROM session_members"),
            ("INSERT INTO notification_results VALUES('test-1','report','eligible','ready')", "DELETE FROM notification_results"),
            ("UPDATE jobs SET status='recorded' WHERE id='test-1'", "UPDATE jobs SET status='blocked' WHERE id='test-1'"),
        ]
        for mutation, undo in mutations:
            with self.subTest(mutation=mutation):
                with self.p.connect() as con:
                    con.execute(mutation)
                with self.assertRaisesRegex(ValueError, 'Outbox order test-1:.*missing packet.*review'):
                    self.p.pending()
                with self.p.connect() as con:
                    con.execute(undo)
        self.p.evidence_dir('test-1').mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, 'Outbox order test-1:.*missing packet'):
            self.p.pending()

    def test_outbox_does_not_trust_withdrawal_prose_without_history(self):
        self.withdrawn_fixture()
        with self.p.connect() as con:
            con.execute("DELETE FROM events WHERE id='test-1'")
        with self.assertRaisesRegex(ValueError, 'Outbox order test-1:.*missing packet'):
            self.p.pending()
        with self.p.connect() as con:
            self.p.event(con, 'test-1', 'queued')
            self.p.event(con, 'test-1', 'running')
            self.p.event(con, 'test-1', 'blocked', 'Withdrawn before launch')
        with self.assertRaisesRegex(ValueError, 'Outbox order test-1:.*missing packet'):
            self.p.pending()

    def test_outbox_missing_or_invalid_packet_path_is_not_withdrawal(self):
        original = self.withdrawn_fixture()
        for path, content in [('missing.json', None), ('invalid.json', '{broken')]:
            with self.subTest(path=path):
                packet = self.root / path
                if content:
                    packet.write_text(content, encoding='utf-8')
                with self.p.connect() as con:
                    con.execute("UPDATE jobs SET packet=? WHERE id='test-1'", (str(packet),))
                with self.assertRaisesRegex(ValueError, 'Outbox order test-1: packet verification failed'):
                    self.p.pending()
                self.assertIsNone(self.p.get('test-1')['delivery'])
                self.assertEqual(self.p.get('test-1')['request'], original['request'])

    def test_outbox_checks_tampered_packet_even_without_eligible_report(self):
        packet = self.final_fixture([{'name': 'subject-check', 'result': 'passed'}])
        entry = packet['files'][0]
        Path(entry['path']).write_text('tampered', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Outbox order final-fixture:.*manifest mismatch'):
            self.p.pending()

    def test_packet_pins_manifest_declared_logs_but_not_backups(self):
        self.automatic_submit()
        run = self.root / 'runtime/runs/logs'
        log = run / 'evidence' / 'vrserver.txt'
        log.parent.mkdir(parents=True)
        log.write_bytes(b'raw SteamVR data')
        (log.parent / 'unlisted-private.txt').write_bytes(b'not declared')
        backup = run / 'backups' / 'private.json'
        mod.write(backup, {'secret': 'excluded'})
        mod.write(log.parent / 'manifest.json', [{'name': log.name, 'sha256': mod.digest(log)}])
        mod.write(run / 'state.json', {'id': 'logs', 'done': True, 'restored': True,
                                      'restoreErrors': [], 'snapshots': []})
        mod.write(run / 'result.json', {'checks': [], 'result': 'failed',
                                       'restored': True, 'restoreErrors': []})
        packet = self.p.finish('test-1', 'failed', 'test fixture', run, True)
        paths = {Path(p['path']) for p in packet['files']}
        self.assertIn(log, paths)
        self.assertIn(log.parent / 'manifest.json', paths)
        self.assertNotIn(backup, paths)
        self.assertNotIn(log.parent / 'unlisted-private.txt', paths)

    def test_raw_logs_tampering_and_traversal_refuse_packaging(self):
        run = self.root / 'runtime/runs/logs'
        log = run / 'evidence' / 'mod.log'
        log.parent.mkdir(parents=True)
        log.write_bytes(b'original')
        mod.write(log.parent / 'manifest.json', [{'name': log.name, 'sha256': mod.digest(log)}])
        log.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'changed'):
            mod.raw_evidence_pins(run)
        mod.write(log.parent / 'manifest.json', [{'name': '../private.json', 'sha256': '0' * 64}])
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            mod.raw_evidence_pins(run)

    def final_fixture(self, checks, reason="", outcome="failed", restored=True, native_proof=None, later_role="subject"):
        self.automatic_submit()
        self.order["testing"]["checks"].append({"name": "later-check", "role": later_role})
        # Author this plan before submission under a new immutable fixture ID.
        self.order["id"] = "final-fixture"
        self.automatic_submit(testing=self.order["testing"])
        folder = self.root / "runtime/runs/final-fixture"
        mod.write(folder / "state.json", {"id": "run-fixture", "order": {"id": "final-fixture"},
                  "done": True, "restored": restored, "restoreErrors": []})
        mod.write(folder / "result.json", {"checks": checks, "result": outcome, "reason": reason,
                  "restored": restored, "restoreErrors": []})
        if native_proof:
            for name in ("state", "result"):
                target = folder / (name + ".json")
                value = mod.read(target)
                value.update(native_proof.get(name, {}))
                mod.write(target, value)
            (folder / "steps.jsonl").write_text("".join(json.dumps(e) + "\n" for e in native_proof.get("events", [])), encoding="utf-8")
        return self.p.finish("final-fixture", outcome, reason, folder, restored)

    def test_before_subject_boundary_never_marks_tested_or_notifies(self):
        self.final_fixture([{"name": "fixture-loaded", "result": "passed"}], "Windows foreground refused")
        self.ready("final-fixture")
        item = next(b for b in self.p.board() if b["id"] == "final-fixture")
        self.assertEqual(item["testOutcome"], "not_started")
        self.assertEqual(item["testingLifecycle"], "not_started")
        self.assertEqual(item["notificationEligibility"], "suppressed")
        self.assertFalse(self.p.pending())
        with self.assertRaisesRegex(ValueError, "notification prohibited"):
            self.p.delivered("final-fixture", "Must not create receipt")
        self.assertIsNone(self.p.get("final-fixture")["delivery"])

    def test_boundary_needs_one_performed_check_or_observation(self):
        boundary = {"name": "subject-check"}
        cases = [
            ([{**boundary, "result": "not_run"}], False),
            ([{**boundary, "result": "unavailable"}], False),
            ([{**boundary, "result": "unknown"}], False),
            ([{**boundary, "result": "passed"}, {**boundary, "result": "failed"}], False),
            ([{**boundary, "result": "passed", "failureKind": "tool_execution_failed"}], False),
            ([{**boundary, "result": "observed", "observation": None}], False),
            ([{**boundary, "result": "failed", "failureKind": "assertion_failed", "observation": None}], False),
            ([{**boundary, "result": "failed", "failureKind": "tool_execution_failed"}], False),
            ([{**boundary, "result": "failed", "failureKind": "deadline_exceeded"}], False),
            ([{**boundary, "result": "failed", "failureKind": "evidence_unavailable"}], False),
            ([{**boundary, "result": "failed", "failureKind": "assertion_failed", "observation": {"value": 0}}], True),
            ([{**boundary, "result": "failed", "failureKind": "assertion_timeout", "observation": {"value": 0}}], True),
            ([{**boundary, "result": "observed", "observation": {"value": 0}}], True),
        ]
        for checks, started in cases:
            with self.subTest(checks=checks):
                fixture = Tests()
                fixture.setUp()
                try:
                    fixture.final_fixture(checks)
                    fixture.ready("final-fixture")
                    item = next(row for row in fixture.p.board() if row["id"] == "final-fixture")
                    self.assertEqual(item["testingLifecycle"], "completed" if started else "not_started")
                    self.assertEqual(bool(fixture.p.pending()), started)
                    if not started:
                        with self.assertRaisesRegex(ValueError, "notification prohibited"):
                            fixture.p.delivered("final-fixture", "Premature receipt")
                        self.assertIsNone(fixture.p.get("final-fixture")["delivery"])
                finally:
                    fixture.doCleanups()

    def test_subject_mismatch_partial_coverage_is_separate_from_assertion_stop(self):
        self.final_fixture([{"name": "subject-check", "result": "failed"}], "Assertion failed: subject-check")
        self.ready("final-fixture")
        report = mod.read(self.p.pending()[0]["report"])["orders"][0]["testResult"]
        self.assertEqual(report["outcome"], "tested_with_errors")
        self.assertEqual(report["execution"]["terminationCause"], "assertion_stop")
        self.assertEqual(report["coverage"]["failed"], 1)
        self.assertEqual(report["coverage"]["not_run"], 1)
        self.assertIsNone(report["analysis"])

    def test_typed_step_failures_separate_unavailable_evidence_from_assertions(self):
        failed = {"name": "later-check", "result": "failed"}
        assertion = {**failed, "failureKind": "assertion_failed", "observation": {"value": 0}}
        unavailable = {**failed, "failureKind": "evidence_unavailable", "observation": {"other": 0}}
        cases = [
            ([unavailable], "subject", "interrupted_external", "unavailable", True),
            ([{**failed, "failureKind": "tool_execution_failed"}], "subject", "interrupted_external", "unavailable", True),
            ([{**failed, "failureKind": "deadline_exceeded"}], "subject", "interrupted_external", "unavailable", True),
            ([unavailable], "fixture", "interrupted_external", "unavailable", True),
            ([assertion], "fixture", "interrupted_external", "failed", True),
            ([assertion], "tooling", "interrupted_external", "failed", True),
            ([assertion], "subject", "tested_with_errors", "failed", False),
            ([{**assertion, "observation": None}], "subject", "incomplete", "unavailable", False),
            ([{**failed, "failureKind": "unknown_kind"}], "subject", "incomplete", "unavailable", False),
            ([unavailable, unavailable], "subject", "incomplete", "unavailable", False),
        ]
        for checks, role, outcome, status, interrupted in cases:
            with self.subTest(checks=checks, role=role):
                fixture = Tests()
                fixture.setUp()
                try:
                    fixture.final_fixture([{"name": "subject-check", "result": "passed"}, *checks], later_role=role)
                    fixture.ready("final-fixture")
                    message, = fixture.p.pending()
                    report = mod.read(message["report"])["orders"][0]["testResult"]
                    self.assertTrue(report["testingStarted"])
                    self.assertEqual(report["outcome"], outcome)
                    self.assertEqual(report["interruptionObserved"], interrupted)
                    self.assertEqual(report["subjectMismatchObserved"], outcome == "tested_with_errors")
                    counts = report["coverage"]
                    self.assertEqual(counts["passed"], 1)
                    self.assertEqual(counts["performed"], 2 if status == "failed" else 1)
                    self.assertEqual(counts[status], 1)
                    self.assertEqual(counts["checks"][1]["role"], role)
                    self.assertEqual(counts["checks"][1]["status"], status)
                    self.assertEqual(counts["checks"][1].get("failureKind"), checks[0]["failureKind"] if len(checks) == 1 else None)
                finally:
                    fixture.doCleanups()

    def test_mismatch_and_external_interruption_are_both_preserved(self):
        self.final_fixture([{"name": "subject-check", "result": "failed"}], "Owned process exited unexpectedly")
        self.ready("final-fixture")
        report = mod.read(self.p.pending()[0]["report"])["orders"][0]["testResult"]
        self.assertEqual(report["outcome"], "tested_with_errors")
        self.assertTrue(report["interruptionObserved"])
        self.assertTrue(report["subjectMismatchObserved"])
        self.assertEqual(report["execution"]["terminationCause"], "unexpected_process_exit")

    def test_normal_close_requires_all_checks_and_requested_data_for_success(self):
        packet = self.final_fixture([{"name": n, "result": "passed"} for n in ("subject-check", "later-check")], outcome="passed")
        path = self.root / "complete.json"
        pin = next(e for e in packet["files"] if Path(e["path"]).name == "result.json")
        mod.write(path, {"schemaVersion": 1, "id": "all-complete", "orderIds": ["final-fixture"],
                        "summary": "Checks and data collected", "collectionFinished": True,
                        "dataCoverage": {"final-fixture": [{"name": "state", "status": "collected", "evidence": [pin]}]}})
        self.p.report_ready(path)
        entry = mod.read(self.p.pending()[0]["report"])["orders"][0]["testResult"]
        self.assertEqual(entry["outcome"], "tested_successfully")
        self.assertEqual(entry["execution"]["terminationCause"], "normal_close")

    def test_passed_process_without_data_is_incomplete(self):
        self.final_fixture([{"name": n, "result": "passed"} for n in ("subject-check", "later-check")], outcome="passed")
        self.ready("final-fixture")
        self.assertEqual(self.p.pending()[0]["testOutcome"], "incomplete")

    def test_report_must_wait_for_completion_restoration_and_later_origin_work(self):
        self.final_fixture([{"name": "subject-check", "result": "passed"}], restored=False)
        with self.assertRaisesRegex(ValueError, "Restore"):
            self.ready("final-fixture")
        self.assertFalse(self.p.pending())

    def test_packet_alone_and_running_order_never_expose_tested_status(self):
        self.submit()
        self.p.assisted_start("test-1")
        self.assertIsNone(self.p.board()[0]["testOutcome"])
        self.assertEqual(self.p.board()[0]["testingLifecycle"], "awaiting_factual_start")
        self.observed()
        self.p.finish("test-1", "collected", "Done")
        self.assertIsNone(self.p.board()[0]["testOutcome"])
        self.assertFalse(self.p.pending())
        with self.assertRaisesRegex(ValueError, "notification prohibited"):
            self.p.delivered("test-1", "Premature receipt")

    def test_automatic_claim_is_separate_from_factual_test_start(self):
        self.automatic_submit()
        self.p.release_batch(self.approval(False))
        self.assertEqual(self.p.claim()["id"], "test-1")
        with self.p.connect() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM attempts").fetchone()[0], 0)
        item, = self.p.board()
        self.assertEqual(item["status"], "running")
        self.assertEqual(item["testingLifecycle"], "awaiting_factual_start")
        self.assertIsNone(item["testOutcome"])

    def test_legacy_boundary_and_late_unpinned_checkpoint_stay_suppressed(self):
        self.order.pop("testing")
        self.submit()
        self.p.assisted_start("test-1")
        self.p.finish("test-1", "collected", "Done")
        self.observed()
        self.ready("test-1")
        self.assertFalse(self.p.pending())
        self.assertEqual(self.p.board()[0]["testOutcome"], "not_started")

    def test_declared_but_unpinned_late_observation_cannot_create_test_start(self):
        self.submit()
        self.p.assisted_start("test-1")
        self.p.finish("test-1", "collected", "Done")
        self.observed()
        self.ready("test-1")
        self.assertFalse(self.p.pending())

    def test_raw_packet_and_original_notes_stay_immutable(self):
        self.submit()
        self.p.assisted_start("test-1")
        self.p.note("test-1", "observation", "Before report")
        self.observed()
        self.p.finish("test-1", "collected", "Done")
        packet = Path(self.p.get("test-1")["packet"])
        before = packet.read_bytes()
        self.p.note("test-1", "tool_improvement", "Later note")
        self.assertEqual(packet.read_bytes(), before)
        self.ready("test-1")
        self.assertTrue(self.p.pending())
        with self.assertRaisesRegex(ValueError, "immutable"):
            self.p.finish("test-1", "collected", "Changed")

    def test_final_report_provenance_and_idempotency(self):
        self.submit()
        self.p.assisted_start("test-1")
        self.observed()
        self.p.finish("test-1", "collected", "Done")
        result = self.ready("test-1")
        self.assertTrue(self.ready("test-1")["duplicate"])
        target = Path(result["report"])
        target.write_text(target.read_text() + " ")
        with self.assertRaisesRegex(ValueError, "report hash mismatch"):
            self.p.pending()
        with self.assertRaisesRegex(ValueError, "report hash mismatch"):
            self.p.delivered("test-1", "No receipt")

    def test_released_same_origin_successor_defers_finalization(self):
        self.submit()
        self.p.assisted_start("test-1")
        self.observed()
        self.p.finish("test-1", "collected", "Done")
        self.order["id"] = "successor"
        self.automatic_submit()
        self.p.release_batch(self.approval(False, orderIds=["successor"]))
        with self.assertRaisesRegex(ValueError, "still pending"):
            self.ready("test-1")
        self.assertFalse(self.p.pending())

    def test_preparation_app_grant_rejected_and_file_origin_verified(self):
        self.p.register_cycle(self.approval())
        self.p.request_slot(self.ticket("slot-1", "cycle-1", "test-1"))
        self.p.grant_slot()
        with self.assertRaisesRegex(ValueError, "prohibited"):
            self.p.slot_notified("slot-1", "App receipt")
        self.ack("slot-1")
        path = self.root / "slot-1-ack.json"
        value = mod.read(path)
        value["sourceThreadId"] = "wrong"
        mod.write(path, value)
        with self.assertRaisesRegex(ValueError, "exact origin"):
            self.p.acknowledge_slot("slot-1", path)

    def test_control_chain_can_declare_launch_attempt_as_its_subject_boundary(self):
        self.automatic_submit()
        self.order["id"] = "control-chain"
        testing = {"start": {"kind": "event", "event": "phase", "name": "start-skse"}, "checks": []}
        self.automatic_submit(testing=testing)
        run = self.root / "runtime/runs/control-chain"
        mod.write(run / "state.json", {"order": {"id": "control-chain"}, "done": True, "restored": True})
        mod.write(run / "result.json", {"checks": [], "restored": True})
        (run / "steps.jsonl").write_text(json.dumps({"kind": "phase", "name": "start-skse"}) + "\n")
        self.p.finish("control-chain", "failed", "Windows foreground refused", run, True)
        self.ready("control-chain")
        self.assertEqual(self.p.pending()[0]["testOutcome"], "interrupted_external")

    def test_fixture_failure_after_subject_start_is_external_not_subject_error(self):
        self.automatic_submit()
        self.order["id"] = "tool-failure"
        testing = {"start": {"kind": "check", "name": "subject-check"},
                   "checks": [{"name": "subject-check", "role": "subject"}, {"name": "quality", "role": "tooling"}]}
        self.automatic_submit(testing=testing)
        run = self.root / "runtime/runs/tool-failure"
        mod.write(run / "state.json", {"order": {"id": "tool-failure"}, "done": True, "restored": True})
        mod.write(run / "result.json", {"checks": [{"name": "subject-check", "result": "passed"}, {"name": "quality", "result": "failed"}], "restored": True})
        self.p.finish("tool-failure", "failed", "Assertion failed: quality", run, True)
        self.ready("tool-failure")
        self.assertEqual(self.p.pending()[0]["testOutcome"], "interrupted_external")

    def test_eligible_report_becomes_temporarily_hidden_during_new_origin_work(self):
        self.submit()
        self.p.assisted_start("test-1")
        self.observed()
        self.p.finish("test-1", "collected", "Done")
        self.ready("test-1")
        self.assertTrue(self.p.pending())
        self.order["id"] = "next-player-test"
        self.submit()
        self.p.assisted_start("next-player-test")
        self.assertFalse(self.p.pending())
        with self.assertRaisesRegex(ValueError, "still pending"):
            self.p.delivered("test-1", "Premature receipt")

    def test_file_ack_tampering_stops_order_admission(self):
        self.p.register_cycle(self.approval())
        self.automatic_submit(self.cycle())
        ack = self.root / "slot-test-1-ack.json"
        ack.write_text(ack.read_text() + " ")
        self.order["id"] = "tampered-ack"
        with self.p.connect() as con:
            with self.assertRaisesRegex(ValueError, "file acknowledgment"):
                self.p.validate_cycle(con, mod.read(self.file))

    def test_before_test_cycle_abort_stops_without_notification_or_next_iteration(self):
        self.p.register_cycle(self.approval())
        self.automatic_submit(self.cycle())
        self.p.finish("test-1", "blocked", "Refused before testing")
        self.ready("test-1")
        self.assertFalse(self.p.pending())
        self.assertEqual(self.p.cycle_state("cycle-1")["status"], "blocked")
        self.assertEqual(self.p.board()[0]["testOutcome"], "not_started")

    def test_root_from_checkout_location_is_never_guessed(self):
        # TEMP may itself be inside a real host session. Model the missing
        # configuration explicitly and verify that no checkout path is used.
        cwd = Path(tempfile.gettempdir()).resolve() / "unconfigured-host"
        with (patch.dict(os.environ, {}, clear=True), patch.object(mod.Path, "cwd", return_value=cwd),
              patch.object(mod.Path, "is_file", autospec=True, return_value=False) as probe):
            with self.assertRaisesRegex(ValueError, "--root"):
                mod.session_root()
        expected = {root / "local/skyrim-polygon/config.json" for root in (cwd, *cwd.parents)}
        self.assertTrue(probe.called)
        self.assertTrue(all(call.args[0] in expected for call in probe.call_args_list))

    def test_explicit_root_wins_and_nested_cwd_finds_host(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"SKYRIM_POLYGON_ROOT": folder}, clear=True):
            root = Path(folder).resolve()
            self.assertEqual(mod.session_root(), root)
            self.assertEqual(mod.session_root(root / "other"), root / "other")
            mod.write(root / "local/skyrim-polygon/config.json", {})
            with patch.dict(os.environ, {}, clear=True), patch.object(mod.Path, "cwd", return_value=root / "nested"):
                self.assertEqual(mod.session_root(), root)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.p = mod.Polygon(self.root)
        native_idle = patch.object(mod.Polygon, "environment_idle", return_value=True)
        native_idle.start()
        self.addCleanup(native_idle.stop)
        self.input = self.root / "subject.dll"
        self.input.write_bytes(b"test build")
        self.order = {"schemaVersion": 1, "id": "test-1", "mode": "assisted", "subject": "Fixture mod",
                      "sourceChat": "fixture", "sourceThreadId": "thread-1", "profile": "Test",
                      "purpose": "Collect state", "collect": ["state"],
                      "testing": {"start": {"kind": "observation", "query": {"tool": "inspect", "args": {"kind": "state"}}}},
                      "inputs": [{"path": str(self.input), "sha256": mod.digest(self.input)}],
                      "playerSteps": ["Enter fixture"], "observations": [{"tool": "inspect", "args": {"kind": "state"}}]}
        self.file = self.root / "order.json"

    def submit(self):
        mod.write(self.file, self.order)
        return self.p.submit(self.file)

    def automatic_submit(self, cycle=None, testing=None):
        self.order.update(mode="automatic", config="config.json", scenario="scenario.json",
                          testing=testing or {"start": {"kind": "check", "name": "subject-check"},
                                   "checks": [{"name": "subject-check", "role": "subject"}]})
        if cycle is not None:
            self.order["cycle"] = cycle
            try:
                approval = json.loads(self.p.cycle_state(cycle["id"])["authorization"])
            except ValueError:
                approval = None
            if approval and 1 <= cycle["iteration"] <= approval["maxIterations"] and self.order["sourceThreadId"] == approval["sourceThreadId"]:
                slots = [s for s in self.p.slots() if (s["cycle_id"], s["iteration"]) == (cycle["id"], cycle["iteration"])]
                if not slots:
                    slot_id = "slot-" + self.order["id"]
                    ticket = self.root / (slot_id + ".json")
                    mod.write(ticket, {"schemaVersion": 1, "id": slot_id, "cycleId": cycle["id"],
                              "iteration": cycle["iteration"], "orderId": self.order["id"],
                              "sourceChat": self.order["sourceChat"], "sourceThreadId": self.order["sourceThreadId"],
                              "writePaths": [str(self.input)]})
                    self.p.request_slot(ticket)
                    grant = self.p.grant_slot()
                    if grant.get("id") == slot_id and grant["status"] == "reserved":
                        self.ack(slot_id)
                    cycle["slotId"] = slot_id
                else:
                    cycle["slotId"] = slots[0]["id"]
        mod.write(self.root / "config.json", {"runtime": str(self.root / "runtime")})
        mod.write(self.root / "scenario.json", {"fixture": "offline"})
        # A stub config/scenario parser: no external runtime or process is used.
        config = types.ModuleType("skyrim_autotest.config")
        config.load = mod.read
        with patch.object(self.p, "executor", return_value=(self.root, lambda s: None)), patch.dict(mod.sys.modules, {"skyrim_autotest.config": config}):
            return self.submit()

    def approval(self, cycle=True, **changes):
        evidence = self.root / "owner-start.txt"
        evidence.write_text("Owner: start the full cycle for Fixture mod; or start this ready batch.", encoding="utf-8")
        value = {"schemaVersion": 1, "id": "cycle-1" if cycle else "batch-1", "deadlineUtc": time.time() + 3600,
                 "ownerAuthorization": {"threadId": "owner-thread", "messageId": "owner-turn", "quote": "Owner: start",
                                        "path": str(evidence), "sha256": mod.digest(evidence), "verifiedBy": "fixture"}}
        if cycle:
            value.update(sourceChat="fixture", sourceThreadId="thread-1", subject="Fixture mod", profile="Test",
                         scopeId="fixture-task", task="Fix the fixture", allowedChanges=["Fixture module"],
                         stopCriteria="Fixture acceptance", maxIterations=3)
        else:
            value["orderIds"] = ["test-1"]
        value.update(changes)
        path = self.root / (value["id"] + ".json")
        mod.write(path, value)
        return path

    def cycle(self, iteration=1, **changes):
        return dict(id="cycle-1", scopeId="fixture-task", iteration=iteration, buildId="build-" + str(iteration), **changes)

    def completed_cycle_iteration(self):
        self.p.register_cycle(self.approval())
        self.automatic_submit(self.cycle())
        self.assertIsNotNone(self.p.claim())
        self.finish_cycle_fixture("test-1", "run-1")
        self.ready("test-1")
        message, = self.p.pending()
        self.p.delivered(message['notificationId'], app_receipt(message))
        packet_path = Path(self.p.get("test-1")["packet"])
        decision = self.root / "analysis.json"
        mod.write(decision, {"cycleId": "cycle-1", "previousOrderId": "test-1", "previousPacketSha256": mod.digest(packet_path),
                  "sourceThreadId": "thread-1", "action": "fix-and-retest", "reason": "Bounded fixture fix",
                  "withinScope": True, "evidenceComplete": True, "toolingHealthy": True, "criteriaUnmet": True})
        self.order["id"] = "test-2"
        self.input.write_bytes(b"fixed installed build")
        self.order["inputs"][0]["sha256"] = mod.digest(self.input)
        return self.cycle(2, previousOrderId="test-1", previousPacketSha256=mod.digest(packet_path),
                          decision={"path": str(decision), "sha256": mod.digest(decision)})

    def finish_cycle_fixture(self, job, run):
        folder = self.root / "runtime/runs" / run
        archive = folder / "test-profile"
        (archive / "saves").mkdir(parents=True)
        (archive / "saves/fixture.ess").write_bytes(b"fake save")
        mod.write(folder / "state.json", {"order": {"id": job}, "done": True, "restored": True,
                  "profileArchive": str(archive), "testProfile": str(self.root / "profiles" / ("Autotest-" + run))})
        mod.write(folder / "result.json", {"restored": True, "result": "failed", "restoreErrors": [],
                  "checks": [{"name": "subject-check", "result": "failed"}]})
        self.p.finish(job, "failed", "Prescribed assertion mismatch", folder, True)

    def ack(self, slot):
        grant = next(s for s in self.p.slots() if s["id"] == slot)
        request = json.loads(grant["request"])
        path = self.root / (slot + "-ack.json")
        mod.write(path, {"schemaVersion": 1, "slotId": slot, "cycleId": grant["cycle_id"],
                         "iteration": grant["iteration"], "orderId": grant["order_id"],
                         "sourceChat": request["sourceChat"], "sourceThreadId": request["sourceThreadId"],
                         "grantSha256": grant["grantSha256"]})
        return self.p.acknowledge_slot(slot, path)

    def observed(self, job='test-1'):
        path = self.p.evidence_dir(job) / 'observations.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"observations": [{"query": self.order["observations"][0], "response": {"state": "fixture"}}]}) + "\n")

    def ready(self, *ids):
        path = self.root / ("report-" + ids[0] + ".json")
        mod.write(path, {"schemaVersion": 1, "id": "report-" + ids[0], "orderIds": list(ids),
                         "summary": "Offline final evidence", "collectionFinished": True})
        return self.p.report_ready(path)

    def ticket(self, slot, cycle, order, iteration=1, chat="fixture", thread="thread-1"):
        path = self.root / (slot + ".json")
        mod.write(path, {"schemaVersion": 1, "id": slot, "cycleId": cycle, "iteration": iteration,
                        "orderId": order, "sourceChat": chat, "sourceThreadId": thread, "writePaths": [str(self.input)]})
        return path

    def clearance(self, slot=None, hold=None):
        value = mod.read(self.approval(False, deadlineUtc=None))
        value.update(slotId=slot, holdId=hold, installationSettled=True)
        path = self.root / "clearance.json"
        mod.write(path, value)
        return path

    def test_three_cycles_fifo_fairness_and_independent_cancellation(self):
        self.completed_cycle_iteration()  # A1 finished; A may request A2.
        self.p.register_cycle(self.approval(id="cycle-b", sourceChat="fixture-b", sourceThreadId="thread-b", subject="Fixture B"))
        self.p.register_cycle(self.approval(id="cycle-c", sourceChat="fixture-c", sourceThreadId="thread-c", subject="Fixture C"))
        b = self.ticket("slot-b1", "cycle-b", "test-b1", chat="fixture-b", thread="thread-b")
        self.p.request_slot(b)
        self.assertTrue(self.p.request_slot(b)["duplicate"])
        self.p.request_slot(self.ticket("slot-c1", "cycle-c", "test-c1", chat="fixture-c", thread="thread-c"))
        self.p.request_slot(self.ticket("slot-a2", "cycle-1", "test-2", iteration=2))
        self.assertEqual(self.p.grant_slot()["id"], "slot-b1")
        other = mod.Polygon(self.root)
        self.assertEqual(other.grant_slot()["id"], "slot-b1")
        self.ack("slot-b1")
        self.assertTrue(self.ack("slot-b1")["duplicate"])
        self.p.stop_cycle("cycle-b", "cancelled", "Owner cancelled B only")
        self.assertEqual(self.p.grant_slot()["status"], "blocked")
        self.p.clear_slot("slot-b1", self.clearance(slot="slot-b1"))
        self.assertEqual(self.p.grant_slot()["id"], "slot-c1")
        self.assertEqual(self.p.cycle_state("cycle-1")["status"], "active")
        self.assertEqual(self.p.cycle_state("cycle-c")["status"], "active")

    def test_install_slot_excludes_other_game_orders_and_never_expires_open(self):
        self.automatic_submit()
        self.p.register_cycle(self.approval())
        self.p.request_slot(self.ticket("slot-first", "cycle-1", "test-cycle"))
        self.assertEqual(self.p.grant_slot()["id"], "slot-first")
        self.p.release_batch(self.approval(False))
        self.assertIsNone(self.p.claim())
        with self.assertRaisesRegex(ValueError, "installation/run slot"):
            self.p.check_launch_authorization(self.order)
        with patch.object(mod.time, "time", return_value=time.time() + 7200):
            self.assertEqual(self.p.grant_slot()["status"], "blocked")
        self.assertEqual(self.p.pipeline_status()["slots"][0]["status"], "blocked")

    def test_shared_tooling_hold_stops_all_dispatch_but_not_result_delivery(self):
        self.completed_cycle_iteration()
        self.p.hold_pipeline("observer-fault", "Observer schema/provenance is uncertain")
        self.assertIsNone(self.p.claim())
        self.assertEqual(self.p.grant_slot()["status"], "pipeline_held")
        self.p.clear_pipeline("observer-fault", self.clearance(hold="observer-fault"))
        self.assertFalse(self.p.pipeline_status()["holds"])

    def test_slot_origin_and_receipt_required_before_order_admission(self):
        self.p.register_cycle(self.approval())
        with self.assertRaisesRegex(ValueError, "origin mismatch"):
            self.p.request_slot(self.ticket("slot-bad", "cycle-1", "test-1", thread="wrong-thread"))
        self.p.request_slot(self.ticket("slot-real", "cycle-1", "test-1"))
        self.p.grant_slot()
        order = dict(self.order, mode="automatic", cycle=dict(self.cycle(), slotId="slot-real"))
        with self.p.connect() as con:
            with self.assertRaisesRegex(ValueError, "file acknowledgment"):
                self.p.validate_cycle(con, order)

    def test_manual_released_batch_precedes_new_install_reservations(self):
        self.automatic_submit()
        self.p.release_batch(self.approval(False))
        self.p.register_cycle(self.approval())
        self.p.request_slot(self.ticket("slot-later", "cycle-1", "test-cycle"))
        self.assertEqual(self.p.grant_slot()["status"], "manual_batch_pending")

    def test_external_manual_game_refuses_preparation_grant(self):
        self.p.register_cycle(self.approval())
        self.p.request_slot(self.ticket("slot-later", "cycle-1", "test-cycle"))
        with patch.object(self.p, "environment_idle", return_value=False):
            self.assertEqual(self.p.grant_slot()["status"], "external_game_or_vr_busy")
        self.assertEqual(self.p.slots()[0]["status"], "waiting")

    def test_uncertain_restoration_retains_global_install_barrier(self):
        self.p.register_cycle(self.approval())
        self.automatic_submit(self.cycle())
        self.p.claim()
        self.p.finish("test-1", "failed", "Restore failed", restored=False)
        status = self.p.pipeline_status()
        self.assertTrue(status["holds"])
        self.assertEqual(status["slots"][0]["status"], "blocked")

    def test_standard_submit_waits_for_owner_batch_and_future_orders_wait(self):
        self.automatic_submit()
        self.assertIsNone(self.p.claim())
        self.assertTrue(self.p.board()[0]["awaitingOwnerStart"])
        with self.assertRaisesRegex(ValueError, "manual batch start"):
            self.p.check_launch_authorization(self.order)
        approval = self.approval(cycle=False)
        self.p.release_batch(approval)
        self.assertTrue(self.p.release_batch(approval)["duplicate"])
        self.order["id"] = "test-2"
        self.automatic_submit()
        self.assertEqual(self.p.claim()["id"], "test-1")
        self.p.finish("test-1", "blocked", "Offline prelaunch fixture")
        self.assertIsNone(self.p.claim())
        self.assertEqual(self.p.get("test-2")["status"], "queued")

    def test_manual_batch_provenance_expiry_and_atomic_validation(self):
        self.automatic_submit()
        with self.assertRaises(ValueError):
            self.p.release_batch(self.approval(False, orderIds=["test-1", "unknown"]))
        self.assertIsNone(self.p.claim())
        self.p.release_batch(self.approval(False))
        with patch.object(mod.time, "time", return_value=time.time() + 7200), patch.object(mod.subprocess, "run", side_effect=AssertionError("Must not launch")):
            self.assertEqual(self.p.execute_next()["executionOutcome"], "blocked")

    def test_standard_finite_batch_needs_no_cycle_time_budget(self):
        self.automatic_submit()
        self.p.release_batch(self.approval(False, deadlineUtc=None))
        with patch.object(mod.time, "time", return_value=time.time() + 7200):
            self.p.check_launch_authorization(self.order)

    def test_order_cannot_self_authorize_cycle(self):
        cycle = self.cycle()
        cycle["ownerAuthorization"] = {"quote": "I approve myself"}
        with self.assertRaisesRegex(ValueError, "separately authorized"):
            self.automatic_submit(cycle)
        self.assertFalse(self.p.board())

    def test_registration_requires_pinned_owner_evidence_and_finite_limits(self):
        with self.assertRaises(ValueError): self.p.register_cycle(self.approval(maxIterations=0))
        with self.assertRaises(ValueError): self.p.register_cycle(self.approval(deadlineUtc=float("inf")))
        path = self.approval()
        (self.root / "owner-start.txt").write_text("Changed")
        with self.assertRaises(ValueError): self.p.register_cycle(path)

    def test_cycle_does_not_release_unrelated_standard_order(self):
        self.automatic_submit()
        self.p.register_cycle(self.approval())
        self.order["id"] = "test-cycle"
        self.automatic_submit(self.cycle())
        self.assertEqual(self.p.claim()["id"], "test-cycle")
        self.assertEqual(self.p.get("test-1")["status"], "queued")

    def test_cycle_scope_iteration_and_cancellation_guards(self):
        path = self.approval()
        self.p.register_cycle(path)
        self.assertTrue(self.p.register_cycle(path)["duplicate"])
        with self.assertRaises(ValueError): self.automatic_submit(self.cycle(4))
        self.order["sourceThreadId"] = "wrong-origin"
        with self.assertRaises(ValueError): self.automatic_submit(self.cycle())
        self.order["sourceThreadId"] = "thread-1"
        self.automatic_submit(self.cycle())
        self.p.stop_cycle("cycle-1", "cancelled", "Owner cancelled")
        self.assertTrue(self.p.register_cycle(path)["duplicate"])
        self.assertEqual(self.p.cycle_state("cycle-1")["status"], "cancelled")
        with patch.object(mod.subprocess, "run", side_effect=AssertionError("Must not launch")):
            self.assertEqual(self.p.execute_next()["executionOutcome"], "blocked")

    def test_cycle_linear_continuation_and_duplicate_notification_cannot_branch(self):
        cycle = self.completed_cycle_iteration()
        self.automatic_submit(cycle)
        self.assertTrue(self.automatic_submit(cycle)["duplicate"])
        self.order["id"] = "test-branch"
        with self.assertRaisesRegex(ValueError, "nonbranching|slot"):
            self.automatic_submit(cycle)

    def test_cycle_changed_packet_decision_or_archive_stops_continuation(self):
        cycle = self.completed_cycle_iteration()
        packet = Path(self.p.get("test-1")["packet"])
        packet.write_text(packet.read_text() + " ")
        with self.assertRaisesRegex(ValueError, "packet provenance"):
            self.automatic_submit(cycle)
        cycle["previousPacketSha256"] = mod.digest(packet)
        decision = mod.read(cycle["decision"]["path"])
        decision["previousPacketSha256"] = cycle["previousPacketSha256"]
        mod.write(cycle["decision"]["path"], decision)
        cycle["decision"]["sha256"] = mod.digest(cycle["decision"]["path"])
        (self.root / "runtime/runs/run-1/test-profile/saves/fixture.ess").write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "profile/save evidence"):
            self.automatic_submit(cycle)

    def scenario_correction(self):
        cycle = self.completed_cycle_iteration()
        self.input.write_bytes(b"test build")
        self.order["inputs"][0]["sha256"] = mod.digest(self.input)
        cycle["buildId"] = "build-1"
        decision = mod.read(cycle["decision"]["path"])
        decision["changeKind"] = "scenario"
        decision["reason"] = "Correct author test checkpoint without changing mod"
        mod.write(cycle["decision"]["path"], decision)
        cycle["decision"]["sha256"] = mod.digest(cycle["decision"]["path"])
        return cycle

    def test_scenario_only_cycle_keeps_real_build_and_runs_with_changed_plan(self):
        cycle = self.scenario_correction()
        self.order["testing"]["checks"].append({"name": "corrected-check", "role": "subject"})
        self.automatic_submit(cycle, testing=self.order["testing"])
        stored = json.loads(self.p.get("test-2")["request"])
        self.assertEqual(stored["cycle"]["buildId"], "build-1")
        self.assertEqual(stored["inputs"], json.loads(self.p.get("test-1")["request"])["inputs"])
        self.assertEqual(self.p.claim()["id"], "test-2")

    def test_scenario_only_cycle_refuses_unchanged_test(self):
        cycle = self.scenario_correction()
        with self.assertRaisesRegex(ValueError, "changed test content"):
            self.automatic_submit(cycle, testing=self.order["testing"])

    def test_scenario_only_cycle_refuses_fake_build_or_modified_mod(self):
        cycle = self.scenario_correction()
        self.order["testing"]["checks"].append({"name": "corrected-check", "role": "subject"})
        cycle["buildId"] = "fake-build-2"
        with self.assertRaisesRegex(ValueError, "retain the actual build"):
            self.automatic_submit(cycle, testing=self.order["testing"])
        cycle["buildId"] = "build-1"
        self.input.write_bytes(b"changed mod")
        self.order["inputs"][0]["sha256"] = mod.digest(self.input)
        with self.assertRaisesRegex(ValueError, "retain the actual build"):
            self.automatic_submit(cycle, testing=self.order["testing"])

    def test_cycle_requires_fresh_build_and_healthy_analysis(self):
        cycle = self.completed_cycle_iteration()
        self.input.write_bytes(b"test build")
        self.order["inputs"][0]["sha256"] = mod.digest(self.input)
        with self.assertRaisesRegex(ValueError, "new build"):
            self.automatic_submit(cycle)
        self.input.write_bytes(b"fixed")
        self.order["inputs"][0]["sha256"] = mod.digest(self.input)
        decision = mod.read(cycle["decision"]["path"])
        decision["toolingHealthy"] = False
        mod.write(cycle["decision"]["path"], decision)
        cycle["decision"]["sha256"] = mod.digest(cycle["decision"]["path"])
        with self.assertRaisesRegex(ValueError, "Uncertain"):
            self.automatic_submit(cycle)

    def test_cycle_unverified_restoration_blocks_registration(self):
        self.p.register_cycle(self.approval())
        self.automatic_submit(self.cycle())
        self.p.claim()
        self.p.finish("test-1", "failed", "Restoration unknown", restored=False)
        self.assertEqual(self.p.cycle_state("cycle-1")["status"], "blocked")

    def test_cycle_cancellation_keeps_running_session_barrier(self):
        self.p.register_cycle(self.approval())
        self.automatic_submit(self.cycle())
        self.p.claim()
        self.p.stop_cycle("cycle-1", "cancelled", "Owner cancelled")
        self.assertEqual(self.p.get("test-1")["status"], "running")
        self.assertIsNone(self.p.claim())

    def test_active_profile_is_verified_without_creating_or_switching_one(self):
        self.automatic_submit()
        ini = self.root / "MO2/ModOrganizer.ini"
        ini.parent.mkdir()
        ini.write_text("[General]\nselected_profile=@ByteArray(Test)\n", encoding="utf-8")
        runner = types.SimpleNamespace(P=types.SimpleNamespace(mo2_ini=ini),
                                      native=types.SimpleNamespace(processes=lambda: []))
        before = ini.read_bytes()
        self.assertEqual(self.p.source_profile(self.order, runner), "Test")
        self.assertEqual(ini.read_bytes(), before)
        self.assertFalse((ini.parent / "profiles").exists())
        ini.write_text("selected_profile=@ByteArray(Changed)\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "differs from order"):
            self.p.source_profile(self.order, runner)

    def test_active_profile_reads_live_bridge_when_mo2_is_running(self):
        self.automatic_submit()
        token = self.root / "token.txt"
        token.write_text("offline-fixture-token")
        runner = types.SimpleNamespace(P=types.SimpleNamespace(bridge_token=token, bridge_port=1),
                    native=types.SimpleNamespace(processes=lambda: [{"name": "ModOrganizer.exe"}]),
                    request=lambda port, route, token: {"profile": "Test"})
        self.assertEqual(self.p.source_profile(self.order, runner), "Test")

    def test_exclusive_profile_is_owner_or_active_cycle_decision_only(self):
        self.order["profileSelection"] = {"mode": "exclusive", "authority": "cycle-origin", "reason": "Clean mod set required"}
        with self.assertRaisesRegex(ValueError, "authorized full cycle"):
            self.automatic_submit()
        self.p.register_cycle(self.approval())
        self.order["profile"] = "CleanFixture"
        self.automatic_submit(self.cycle())
        runner = types.SimpleNamespace()  # Exclusive source does not read or alter the active profile.
        self.assertEqual(self.p.source_profile(self.order, runner), "CleanFixture")

    def test_exclusive_standard_profile_requires_pinned_owner_instruction(self):
        self.order["profileSelection"] = {"mode": "exclusive", "authority": "owner", "reason": "Owner requests a clean game"}
        with self.assertRaisesRegex(ValueError, "direct owner evidence"):
            self.automatic_submit()
        approval = mod.read(self.approval(False))
        self.order["profileSelection"]["ownerAuthorization"] = approval["ownerAuthorization"]
        self.automatic_submit()
        self.p.release_batch(self.approval(False))
        self.p.check_launch_authorization(self.order)

    def test_cycle_deadline_or_changed_owner_provenance_refuses_launch(self):
        self.p.register_cycle(self.approval())
        self.automatic_submit(self.cycle())
        with patch.object(mod.time, "time", return_value=time.time() + 7200):
            with self.assertRaisesRegex(ValueError, "deadline"):
                self.p.check_launch_authorization(self.order)
        (self.root / "owner-start.txt").write_text("Changed")
        with self.assertRaisesRegex(ValueError, "provenance changed"):
            self.p.check_launch_authorization(self.order)

    def test_delivery_preserves_first_receipt_and_refuses_wrong_origin(self):
        self.submit()
        self.p.assisted_start("test-1")
        self.observed()
        self.p.finish("test-1", "collected", "Offline collection")
        path = Path(self.p.get("test-1")["packet"])
        packet = mod.read(path)
        packet["sourceThreadId"] = "wrong-thread"
        mod.write(path, packet)
        with self.assertRaisesRegex(ValueError, "origin/order mismatch"): self.p.pending()
        packet["sourceThreadId"] = "thread-1"
        mod.write(path, packet)
        self.ready("test-1")
        message, = self.p.pending()
        self.assertEqual(message['packetSha256'], mod.digest(path))
        self.assertEqual(message['notificationId'], 'order:test-1:origin')
        self.assertIn(message['reportSha256'], message['text'])
        for bad in ('free text', app_receipt(message, threadId='another-thread'),
                    app_receipt(message, reportSha256='0' * 64), app_receipt(message, notificationId='retry:test-1:origin'),
                    app_receipt(message, messageId=''), app_receipt(message)[:-1] + ',"messageId":"duplicate"}'):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, '(Structured|Receipt must match)'):
                self.p.delivered(message['notificationId'], bad)
            self.assertIsNone(self.p.get('test-1')['delivery'])

        original = app_receipt(message)
        self.p.delivered(message['notificationId'], original)
        self.assertTrue(self.p.delivered('test-1', '   ' + original)['duplicate'])
        with self.assertRaisesRegex(ValueError, 'different retained receipt'):
            self.p.delivered(message['notificationId'], app_receipt(message, messageId='another-message'))
        self.assertEqual(json.loads(self.p.get('test-1')['delivery']), json.loads(original))

    def test_history_with_opaque_delivery_is_preserved(self):
        self.submit()
        with self.p.connect() as con:
            con.execute("UPDATE jobs SET status='delivered',delivery='Historical app note' WHERE id='test-1'")
        self.assertEqual(self.p.pending(), [])
        self.assertEqual(self.p.delivered('order:test-1:origin', 'legacy caller'),
                         {'id': 'test-1', 'duplicate': True, 'legacyReceipt': True})
        self.assertEqual(self.p.get('test-1')['delivery'], 'Historical app note')

    def test_final_report_cannot_redirect_verified_order(self):
        self.submit()
        self.p.assisted_start('test-1')
        self.observed()
        self.p.finish('test-1', 'collected', 'Offline collection')
        report_info = self.ready('test-1')
        message, = self.p.pending()
        report = mod.read(report_info['report'])
        report['sourceThreadId'] = 'foreign-thread'
        mod.write(report_info['report'], report)
        with self.p.connect() as con:
            con.execute('UPDATE final_reports SET sha256=? WHERE id=?',
                        (mod.digest(report_info['report']), report_info['id']))
        self.assertFalse(self.p.pending())
        with self.assertRaisesRegex(ValueError, 'does not establish the exact eligible origin'):
            self.p.delivered(message['notificationId'], app_receipt(message))
        self.assertIsNone(self.p.get('test-1')['delivery'])

    def test_distinct_concurrent_receipts_preserve_one_app_message(self):
        self.submit()
        self.p.assisted_start('test-1')
        self.observed()
        self.p.finish('test-1', 'collected', 'Offline collection')
        self.ready('test-1')
        message, = self.p.pending()

        def acknowledge(message_id):
            try:
                self.p.delivered(message['notificationId'], app_receipt(message, messageId=message_id))
            except ValueError as error:
                self.assertIn('different retained receipt', str(error))
                return None
            return message_id

        with ThreadPoolExecutor(max_workers=2) as workers:
            active = list(workers.map(acknowledge, ['first-app-message', 'second-app-message']))
        retained, = [message_id for message_id in active if message_id is not None]
        self.assertEqual(json.loads(self.p.get('test-1')['delivery'])['messageId'], retained)

    def test_stale_eligibility_does_not_block_an_unrelated_ready_report(self):
        assisted_order = dict(self.order)
        self.final_fixture([{'name': 'subject-check', 'result': 'not_run'}])
        projection = self.p.test_projection
        with patch.object(self.p, 'test_projection', side_effect=lambda *args: {**projection(*args), 'testingStarted': True}):
            self.ready('final-fixture')
        retained = next(row for row in self.p.board() if row['id'] == 'final-fixture')
        self.assertEqual(retained['notificationEligibility'], 'review_required')
        self.assertIsNone(retained['testOutcome'])
        retained_file = Path(retained['finalReport'])
        old_bytes = retained_file.read_bytes()

        self.order = dict(assisted_order, id='other-order', sourceChat='other-chat', sourceThreadId='other-thread')
        self.submit()
        self.p.assisted_start('other-order')
        self.observed('other-order')
        self.p.finish('other-order', 'collected', 'Offline collection')
        self.ready('other-order')
        message, = self.p.pending()
        self.assertEqual(message['notificationId'], 'order:other-order:origin')
        with self.assertRaisesRegex(ValueError, 'factual test-start checkpoint'):
            self.p.delivered('order:final-fixture:origin', app_receipt(message))
        self.assertIsNone(self.p.get('final-fixture')['delivery'])
        self.assertEqual(retained_file.read_bytes(), old_bytes)

    def test_duplicate_is_idempotent_changed_order_rejected(self):
        self.submit()
        self.assertTrue(self.submit()["duplicate"])
        self.order["purpose"] = "Different test"
        with self.assertRaises(ValueError): self.submit()
        self.assertEqual(len(self.p.board()), 1)

    def test_changed_installed_build_refuses_before_claim(self):
        self.submit()
        self.input.write_bytes(b"new build")
        with self.assertRaises(ValueError): self.p.assisted_start("test-1")
        self.assertEqual(self.p.get("test-1")["status"], "waiting_player")

    def test_assisted_not_picked_by_automatic_worker(self):
        self.submit()
        self.assertIsNone(self.p.claim())

    def test_two_connections_cannot_claim_two_game_sessions(self):
        self.submit()
        self.order["id"] = "test-2"
        self.submit()
        other = mod.Polygon(self.root)
        self.assertIsNotNone(self.p.claim("assisted", "test-1"))
        self.assertIsNone(other.claim("assisted", "test-2"))

    def test_assisted_start_has_no_game_launch_and_own_voice_cursor(self):
        self.submit()
        heard = self.root / "local/voice/heard.jsonl"
        heard.parent.mkdir(parents=True)
        heard.write_text('{"seq":8,"text":"old"}\n', encoding="utf-8")
        shared = heard.with_name("cursor")
        shared.write_text("3")
        with patch.object(mod.subprocess, "run", side_effect=AssertionError("No subprocess allowed")):
            self.p.assisted_start("test-1")
        state = mod.read(self.p.evidence_dir("test-1") / "assisted-state.json")
        self.assertEqual(state["voiceCursor"], 8)
        self.assertEqual(shared.read_text(), "3")

    def test_assisted_mutation_rejected(self):
        self.order["observations"] = [{"tool": "console", "args": {"command": "coc QASmoke"}}]
        with self.assertRaises(ValueError): self.submit()
        self.order["observations"] = [{"tool": "inspect", "args": {"kind": "world_observer", "action": "delete"}}]
        with self.assertRaises(ValueError): self.submit()

    def test_packet_is_raw_delivery_pending_until_receipt(self):
        self.submit()
        self.p.assisted_start("test-1")
        self.observed()
        packet = self.p.finish("test-1", "collected", "Player finished")
        self.assertIsNone(packet["analysis"])
        self.assertIsNone(packet["restored"])
        self.assertEqual(self.p.pending(), [])
        self.ready("test-1")
        message, = self.p.pending()
        self.assertEqual(message['threadId'], 'thread-1')
        receipt = self.root / 'app-receipt.json'
        receipt.write_text(app_receipt(message), encoding='utf-8')
        with patch('sys.stdout', new_callable=io.StringIO) as out:
            self.assertEqual(mod.main(['--root', str(self.root), 'delivered', message['notificationId'],
                                       '--receipt-file', str(receipt)]), 0)
            self.assertEqual(json.loads(out.getvalue())['status'], 'delivered')
        self.assertFalse(self.p.pending())

    def test_unfinished_run_retains_active_barrier(self):
        self.submit()
        # Simulate a crashed automatic worker, not a live game.
        order = dict(self.order, mode="automatic", resolvedConfig={"runtime": str(self.root / "runtime")})
        with self.p.connect() as con:
            con.execute("UPDATE jobs SET mode='automatic',status='running',request=? WHERE id='test-1'", (json.dumps(order),))
        state_path = self.root / "runtime/runs/run-1/state.json"
        mod.write(state_path, {"order": {"id": "test-1"}, "done": False, "restored": False})
        self.assertEqual(self.p.reconcile(), [])
        self.assertEqual(self.p.get("test-1")["status"], "running")
        self.assertIsNone(self.p.claim())

    def test_completed_run_reconciles_without_rerun(self):
        self.submit()
        order = dict(self.order, mode="automatic", resolvedConfig={"runtime": str(self.root / "runtime")})
        with self.p.connect() as con:
            con.execute("UPDATE jobs SET mode='automatic',status='running',request=? WHERE id='test-1'", (json.dumps(order),))
        folder = self.root / "runtime/runs/run-1"
        mod.write(folder / "state.json", {"order": {"id": "test-1"}, "done": True, "restored": True, "result": "failed"})
        mod.write(folder / "result.json", {"restored": True, "result": "failed", "restoreErrors": []})
        with patch.object(mod.subprocess, "run", side_effect=AssertionError("Must not rerun")):
            self.assertEqual(self.p.reconcile(), ["test-1"])
            self.assertEqual(self.p.reconcile(), [])
        self.assertEqual(mod.read(self.p.get("test-1")["packet"])["executionOutcome"], "failed")

    def test_no_delivery_of_unexecuted_order(self):
        self.submit()
        with self.assertRaises(ValueError): self.p.delivered("test-1", "fake receipt")

    def test_listener_restart_marks_gap_without_replaying_old_speech(self):
        self.submit()
        self.p.assisted_start("test-1")
        mod.write(self.p.local / "config.json", {"devbenchRuntimeFiles": []})
        state_file = self.p.evidence_dir("test-1") / "assisted-state.json"
        state = mod.read(state_file)
        state.update(voiceSession=[999, 1], voiceCursor=8)
        mod.write(state_file, state)
        heard = self.root / "local/voice/heard.jsonl"
        heard.parent.mkdir(parents=True, exist_ok=True)
        heard.write_text('{"seq":9,"at":"1970-01-01T00:01:39+00:00","text":"old"}\n'
                         '{"seq":1,"at":"1970-01-01T00:01:41+00:00","text":"new"}\n', encoding="utf-8")
        with patch.object(mod.time, "time", return_value=100), patch.object(mod, "urlopen", return_value=io.StringIO('{"pid":1,"since":100}')):
            result = self.p.assisted_poll("test-1")
        self.assertEqual([r["text"] for r in result["voice"]], ["new"])
        self.assertTrue(any(e.get("gap") for e in result["errors"]))


if __name__ == "__main__": unittest.main()
