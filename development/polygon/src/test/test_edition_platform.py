"""Exercise exact per-edition selection in disposable queues with fake executors."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

import polygon
import subject_contract as contract
import test_subject_contract as fixtures


class EditionPlatformTests(unittest.TestCase):
    qualify = fixtures.SeparationTests.qualify
    submit = fixtures.SeparationTests.submit
    claimed = fixtures.SeparationTests.claimed

    def setUp(self):
        fixtures.SeparationTests.setUp(self)
        self.host = polygon.read(self.p.local / "config.json")
        self.host["platforms"] = {
            edition: self.make_platform(edition) for edition in ("se", "vr")
        }
        self.save_host()

    def save_host(self):
        polygon.write(self.p.local / "config.json", self.host)

    def make_platform(self, edition):
        root = self.root / edition
        package = root / "skyrim_autotest"
        package.mkdir(parents=True)
        files = {
            root / "run.py": "# Fake executor entrypoint\n",
            package / "__init__.py": "",
            package / "config.py": (
                "import json\nfrom pathlib import Path\n"
                "def load(path):\n"
                "    return json.loads(Path(path).read_text(encoding='utf-8'))\n"
            ),
            package / "scenarios.py": (
                "def validate(scenario):\n"
                "    assert scenario['schemaVersion'] == 1\n"
                "    assert 'edition' not in scenario\n"
            ),
        }
        for path, source in files.items():
            path.write_text(source, encoding="utf-8")
        def pin(path):
            return {"path": str(path), "sha256": polygon.digest(path)}
        configuration = {"game_edition": edition, "runtime": str(root / "runtime")}
        config = root / "runner-config.json"
        polygon.write(config, configuration)
        qualification = root / "qualification.json"
        polygon.write(qualification, {
            "qualified": True, "interface": contract.INTERFACE, "verifiedBy": "offline fixture",
            "reason": "Fake platform with a separate executor for each edition",
            "operations": self.operations, "configurationSha256": contract.identity(configuration),
            "pins": [pin(path) for path in (self.provider, *files)],
            "evidence": [pin(self.evidence)],
        })
        manifest = root / "platform.json"
        polygon.write(manifest, {
            "schemaVersion": 1, "interface": contract.INTERFACE,
            "config": config.name, "operations": self.operations,
            "inputs": [pin(self.provider)], "qualification": pin(qualification),
        })
        return {"executor": str(root), "platformManifest": str(manifest)}

    def test_preview_uses_detached_edition_wire_and_leaves_order_queued(self):
        self.order["subjectPlan"]["edition"] = "se"
        order = self.submit()
        before = self.p.get(order["id"])["request"]
        with patch.object(self.p, "executor", side_effect=AssertionError("global executor used")):
            plan = self.p.preview_standing_platform(order)
        self.assertEqual(plan["configuration"]["game_edition"], "se")
        self.assertEqual(plan["editionSelection"]["executor"], self.host["platforms"]["se"]["executor"])
        self.assertEqual(self.p.get(order["id"])["status"], "queued")
        self.assertEqual(self.p.get(order["id"])["request"], before)
        self.assertFalse(self.p.evidence_dir(order["id"]).exists())
        with self.p.connect() as con:
            self.assertIsNone(con.execute("SELECT id FROM platform_attempts").fetchone())

    def test_edition_plan_refuses_changed_route_and_executor_bytes(self):
        self.order["subjectPlan"]["edition"] = "vr"
        order = self.claimed()
        plan = self.p.prepare_platform(order)
        self.assertEqual(plan["configuration"]["game_edition"], "vr")
        self.host["platforms"]["se"]["executor"] = str(self.root / "unrelated-se")
        self.save_host()
        self.assertEqual(self.p.verify_platform(order), plan)
        executor_file = Path(plan["executor"]) / "skyrim_autotest/config.py"
        original = executor_file.read_bytes()
        executor_file.write_bytes(original + b"# drift")
        with self.assertRaisesRegex(ValueError, "Platform changed"):
            self.p.verify_platform(order)
        executor_file.write_bytes(original)
        self.host["platforms"]["vr"] = self.host["platforms"]["se"]
        self.save_host()
        with self.assertRaisesRegex(ValueError, "Edition platform selection changed"):
            self.p.verify_platform(order)

    def test_missing_or_mismatched_edition_never_uses_a_default(self):
        self.order["subjectPlan"]["edition"] = "se"
        order = self.submit()
        self.host["platforms"].pop("se")
        self.save_host()
        with self.assertRaisesRegex(ValueError, "No exact operator-configured platform"):
            self.p.preview_standing_platform(order)
        self.host["platforms"]["se"] = self.host["platforms"]["vr"]
        self.save_host()
        with self.assertRaisesRegex(ValueError, "does not match requested edition"):
            self.p.preview_standing_platform(order)
        self.assertEqual(self.p.get(order["id"])["status"], "queued")

    def test_declaration_changes_subject_identity_and_accepts_no_executor(self):
        order = self.submit()
        changed = copy.deepcopy(order)
        changed["subjectPlan"]["edition"] = "se"
        self.assertNotEqual(contract.subject_identity(order), contract.subject_identity(changed))
        for invalid in ("SE", {}, None, r"C:\executor"):
            changed["subjectPlan"]["edition"] = invalid
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "must be se or vr"):
                contract.validate(changed["subjectPlan"])
        changed["subjectPlan"]["edition"] = "se"
        changed["subjectPlan"]["executor"] = str(self.executor)
        with self.assertRaisesRegex(ValueError, "optional edition"):
            contract.validate(changed["subjectPlan"])

    def test_undeclared_preview_uses_legacy_default_without_writes(self):
        self.host.update(self.host["platforms"]["vr"])
        self.save_host()
        order = self.submit()
        plan = self.p.preview_standing_platform(order)
        self.assertEqual(plan["configuration"]["game_edition"], "vr")
        self.assertNotIn("editionSelection", plan)

    def test_explicit_edition_does_not_enter_legacy_retry_path(self):
        self.order["subjectPlan"]["edition"] = "se"
        order = self.claimed()
        with self.assertRaisesRegex(ValueError, "separately reviewed retry route"):
            self.p.prepare_platform(order, attempt_id="legacy-attempt")
