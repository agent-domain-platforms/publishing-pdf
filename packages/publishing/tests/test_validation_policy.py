"""Persisted validation-policy compatibility, using real synthetic PDF output.

Run with the package installed and its documented Typst/font environment:
  python -B -m unittest discover -s tests -p test_validation_policy.py -v

Historical evidence is a fixture: a real current validation is copied into the
previous policy-less record shape and given its own content-derived ID/receipt.
This does not execute or redistribute an old renderer. It tests that opening a
persisted database does not silently promote old evidence to the current policy.
"""

from __future__ import annotations

from contextlib import closing
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest

from agent_domain_publishing.engine import Engine
from agent_domain_publishing.store import Store


sys.dont_write_bytecode = True
PACKAGE = Path(__file__).resolve().parents[1]
EXPECTED_POLICY = "fixed-card-ink@1"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


class ValidationPolicyCompatibility(unittest.TestCase):
    def setUp(self):
        self.scratch = (PACKAGE / ".scratch").resolve()
        if not self.scratch.is_relative_to(PACKAGE.resolve()):
            raise AssertionError("scratch directory resolved outside the package")
        self.scratch.mkdir(parents=True, exist_ok=True)
        self.work = Path(tempfile.mkdtemp(prefix="validation-policy-", dir=self.scratch)).resolve()
        self.state = self.work / "state"
        self.state.mkdir()
        self.database = self.state / "state.sqlite3"
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        if os.environ.get("ADP_KEEP_TEST_ARTIFACTS") == "1":
            print(f"Retained validation-policy artifacts: {self.work}", file=sys.stderr)
            return
        target = self.work.resolve()
        if target == self.scratch or not target.is_relative_to(self.scratch):
            raise AssertionError("refusing cleanup outside this test's scratch directory")
        shutil.rmtree(target)

    def run_operation(self, command, request, *, expected_error=None):
        # Reopen SQLite for every call: no correctness depends on a live Engine.
        with Store(self.database) as store:
            response = Engine(store, self.state).run(command, request)
        if expected_error:
            self.assertIs(response.get("ok"), False, response)
            self.assertEqual(response["error"]["code"], expected_error, response)
        else:
            self.assertIs(response.get("ok"), True, response)
        return response

    def export_bytes(self, revision_id, operation_id):
        exported = self.run_operation("export", {"operation_id": operation_id,
                                                  "revision_id": revision_id})
        path = Path(exported["path"]).resolve()
        self.assertTrue(path.is_relative_to((self.state / "exports").resolve()))
        payload = path.read_bytes()
        self.assertEqual(hashlib.sha256(payload).hexdigest(), exported["sha256"])
        return exported, payload

    def protected_rows(self, references, operations):
        """Compare stored JSON and digests, not merely decoded Python values."""
        with closing(sqlite3.connect(self.database)) as connection:
            entries = {
                (kind, id): connection.execute(
                    "SELECT payload,payload_hash FROM entries WHERE kind=? AND id=?",
                    (kind, id)).fetchone()
                for kind, id in references
            }
            receipts = {
                op: connection.execute(
                    "SELECT request_hash,request,response,response_hash FROM ledger WHERE operation_id=?",
                    (op,)).fetchone()
                for op in operations
            }
        self.assertTrue(all(value is not None for value in entries.values()))
        self.assertTrue(all(value is not None for value in receipts.values()))
        return entries, receipts

    def test_old_policy_rejected_then_fresh_validation_commits_once_without_rewriting_history(self):
        initialized = self.run_operation("init", {"operation_id": "init-policy-fixture", "example": True})
        initial_head = self.run_operation("inspect", {})
        self.assertEqual(initial_head["revision"], 0)
        historical_export, historical_pdf = self.export_bytes(initialized["revision_id"], "export-initial")

        candidate = self.run_operation("patch", {
            "operation_id": "make-policy-candidate",
            "base_revision_id": initial_head["revision_id"],
            "changes": [{"sku": "SKU-A", "field": "spec", "value": "300 ml"}],
        })
        rendered = self.run_operation("validate", {
            "operation_id": "render-policy-fixture", "candidate_id": candidate["candidate_id"],
        })
        self.assertIs(rendered["passed"], True, rendered)
        self.assertEqual(rendered.get("validation_policy"), EXPECTED_POLICY)

        historical = []
        with Store(self.database) as store, store.transaction():
            current_record = store.get("validation", rendered["validation_id"])
            for label, policy in (("missing", None), ("different", "fixed-card-ink@0")):
                old = copy.deepcopy(current_record)
                old.pop("validation_id")
                old.pop("validation_policy", None)
                if policy is not None:
                    old["validation_policy"] = policy
                old["validation_id"] = "val-" + digest(old)
                self.assertNotEqual(old["validation_id"], rendered["validation_id"])
                # All other bindings are valid, so rejection must identify the
                # policy rather than a wrong candidate, placement or artifact.
                self.assertEqual(old["candidate_id"], candidate["candidate_id"])
                self.assertEqual(old["candidate_sha256"], candidate["candidate_sha256"])
                self.assertEqual(old["artifact_id"], rendered["artifact_id"])
                operation = "historic-validate-" + label
                request = {"operation_id": operation, "candidate_id": candidate["candidate_id"]}
                response = {"ok": True, "operation_id": operation, **old}
                store.put("validation", old["validation_id"], old)
                store.record_receipt(operation, {"command": "validate", "request": request}, response)
                historical.append((label, old, request, response))

        references = [("revision", initial_head["revision_id"]),
                      ("candidate", candidate["candidate_id"]),
                      ("artifact", historical_export["artifact_id"]),
                      *[("validation", old["validation_id"]) for _, old, _, _ in historical]]
        operations = ["init-policy-fixture", "export-initial",
                      *[request["operation_id"] for _, _, request, _ in historical]]
        before = self.protected_rows(references, operations)

        for label, old, old_request, old_response in historical:
            with self.subTest(policy=label):
                # Old successful receipts remain exact replayable history; this
                # is intentionally different from authorizing a new commit.
                replay = self.run_operation("validate", old_request)
                self.assertEqual(canonical(replay), canonical(old_response))
                status = self.run_operation("status", {"operation_id": old_request["operation_id"]})
                self.assertEqual(canonical(status["receipt"]), canonical(old_response))
                rejected = self.run_operation("commit", {
                    "operation_id": "reject-policy-" + label,
                    "candidate_id": candidate["candidate_id"],
                    "validation_id": old["validation_id"],
                }, expected_error="VALIDATION_STALE")
                self.assertEqual(rejected["error"]["next_action"], "validate_current_candidate")
                self.assertEqual(rejected["error"]["expected_validation_policy"], EXPECTED_POLICY)
                self.assertEqual(self.run_operation("inspect", {}), initial_head)
                exported, pdf = self.export_bytes(initial_head["revision_id"], "export-after-" + label)
                self.assertEqual(exported["artifact_id"], historical_export["artifact_id"])
                self.assertEqual(pdf, historical_pdf)
                self.assertEqual(self.protected_rows(references, operations), before)

        fresh = self.run_operation("validate", {
            "operation_id": "revalidate-under-current-policy", "candidate_id": candidate["candidate_id"],
        })
        self.assertIs(fresh["passed"], True, fresh)
        self.assertEqual(fresh["validation_policy"], EXPECTED_POLICY)
        self.assertNotIn(fresh["validation_id"], [old["validation_id"] for _, old, _, _ in historical])
        commit_request = {"operation_id": "commit-current-policy", "candidate_id": candidate["candidate_id"],
                          "validation_id": fresh["validation_id"]}
        committed = self.run_operation("commit", commit_request)
        self.assertEqual((committed["status"], committed["revision"]), ("committed", 1))
        published = self.run_operation("inspect", {})
        self.assertEqual(published["revision_id"], committed["revision_id"])
        self.assertEqual(self.run_operation("commit", commit_request), committed)
        self.assertEqual(self.run_operation("inspect", {}), published)
        final_export, _ = self.export_bytes(committed["revision_id"], "export-current-policy")
        self.assertEqual(final_export["artifact_id"], fresh["artifact_id"])

        _, old_pdf_after_commit = self.export_bytes(initial_head["revision_id"], "export-history-after-commit")
        self.assertEqual(old_pdf_after_commit, historical_pdf)
        self.assertEqual(self.protected_rows(references, operations), before)
        for _, _, old_request, old_response in historical:
            self.assertEqual(self.run_operation("validate", old_request), old_response)
            self.assertEqual(self.run_operation("status", {"operation_id": old_request["operation_id"]})["receipt"], old_response)
        self.assertEqual(self.run_operation("inspect", {}), published)


if __name__ == "__main__":
    unittest.main()
