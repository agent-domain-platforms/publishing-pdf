"""Composable public-CLI workflows; these are deterministic tests, not LLM trials.

Run after installing the package and test dependencies:
  python -B -m unittest discover -s tests -v

The default public entry point is ``python -m agent_domain_publishing``.
ADP_PUBLISHING_TEST_COMMAND may contain a JSON array such as ["adp-publishing"]
to exercise the installed console script instead. Typst/font configuration is
inherited from the environment; no machine-specific dependency path is embedded.
All requests, logs, states and exports stay inside this package's .scratch/.
Set ADP_KEEP_TEST_ARTIFACTS=1 to retain them after a run.
"""

from __future__ import annotations

import base64
import copy
import hashlib
from importlib import resources
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

try:
    from .pdf_oracle import assert_card_preserved, assert_card_translated, assert_pdf_matches, exact_json
except ImportError:  # unittest discover -s tests imports this file as a top-level module.
    from pdf_oracle import assert_card_preserved, assert_card_translated, assert_pdf_matches, exact_json

sys.dont_write_bytecode = True
PACKAGE = Path(__file__).resolve().parents[1]
CORRECTED_DESCRIPTION = "A comfortable sample cup for everyday use."
ALTERNATE_IMAGE = "sku-a-alt.png"
# Independent expectations for the alpha2 swap; never taken from engine output.
DEFAULT_SLOTS = {"card-A": "SKU-A", "card-B": "SKU-B"}
SWAPPED_SLOTS = {"card-A": "SKU-B", "card-B": "SKU-A"}
SLOT_ORIGINS_MM = {"card-A": (15, 40), "card-B": (110, 40)}


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class PublicCliWorkflows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Fail visibly if required independent checks cannot run; do not count
        # skipped PDF/image checks as successful workflow validation.
        import pdfplumber  # noqa: F401
        import pypdfium2  # noqa: F401
        from PIL import Image  # noqa: F401

        cls.resources = resources.files("agent_domain_publishing").joinpath("resources")
        cls.example = json.loads(cls.resources.joinpath("example.json").read_text(encoding="utf-8"))
        cls.layout = json.loads(cls.resources.joinpath("layout_contract.json").read_text(encoding="utf-8"))
        configured = os.environ.get("ADP_PUBLISHING_TEST_COMMAND")
        cls.command = json.loads(configured) if configured else [sys.executable, "-m", "agent_domain_publishing"]
        if not isinstance(cls.command, list) or not cls.command or not all(isinstance(value, str) and value for value in cls.command):
            raise ValueError("ADP_PUBLISHING_TEST_COMMAND must be a nonempty JSON array of command arguments")

    def setUp(self):
        self.scratch = (PACKAGE / ".scratch").resolve()
        if not self.scratch.is_relative_to(PACKAGE.resolve()):
            raise AssertionError("scratch directory resolved outside the publishing package")
        self.scratch.mkdir(parents=True, exist_ok=True)
        self.work = Path(tempfile.mkdtemp(prefix="public-cli-", dir=self.scratch)).resolve()
        self.sequence = 0
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        if os.environ.get("ADP_KEEP_TEST_ARTIFACTS") == "1":
            print(f"Retained CLI test artifacts: {self.work}", file=sys.stderr)
            return
        # Check the final absolute path before recursive cleanup on Windows.
        target = self.work.resolve()
        if target == self.scratch or not target.is_relative_to(self.scratch):
            raise AssertionError("refusing to clean a path outside this test's scratch directory")
        shutil.rmtree(target)

    def cli(self, state, command, request=None, *, example=False, expected_error=None,
            via_stdin=False, discard_response=False):
        self.sequence += 1
        command_dir = self.work / "commands"
        command_dir.mkdir(exist_ok=True)
        stem = f"{self.sequence:03d}-{command}"
        args = [*self.command, "--state", str(state), command]
        if example:
            args.append("--example")
        input_text = ""
        if request is not None:
            request_text = json.dumps(request, ensure_ascii=False, indent=2) + "\n"
            request_path = command_dir / (stem + ".request.json")
            request_path.write_text(request_text, encoding="utf-8")
            if via_stdin:
                args.extend(["--request", "-"])
                input_text = request_text
            else:
                args.extend(["--request", str(request_path)])
        environment = os.environ.copy()
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        completed = subprocess.run(args, input=input_text, text=True, encoding="utf-8",
                                   stdout=subprocess.DEVNULL if discard_response else subprocess.PIPE,
                                   stderr=subprocess.PIPE, cwd=PACKAGE, env=environment, timeout=120, check=False)
        log = {"command": args, "exit_code": completed.returncode, "stderr": completed.stderr,
               "response_discarded": discard_response,
               "stdout": None if discard_response else completed.stdout}
        (command_dir / (stem + ".execution.json")).write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        wanted_exit = 1 if expected_error else 0
        self.assertEqual(completed.returncode, wanted_exit, json.dumps(log, ensure_ascii=False))
        if discard_response:
            self.assertIsNone(expected_error)
            return None
        try:
            response = json.loads(completed.stdout)
        except (TypeError, json.JSONDecodeError) as error:
            self.fail(f"public CLI did not emit one JSON response: {error}; log={log}")
        self.assertIsInstance(response, dict)
        if expected_error:
            self.assertIs(response.get("ok"), False, response)
            self.assertEqual(response.get("error", {}).get("code"), expected_error, response)
        else:
            self.assertIs(response.get("ok"), True, response)
        return response

    def head(self, state):
        return self.cli(state, "inspect")

    def export(self, state, revision_id, operation_id):
        result = self.cli(state, "export", {"operation_id": operation_id, "revision_id": revision_id})
        path = Path(result["path"]).resolve()
        self.assertTrue(path.is_relative_to((state / "exports").resolve()), result)
        self.assertTrue(path.is_file(), result)
        self.assertEqual(file_sha256(path), result["sha256"])
        return result, path

    def initialize(self, state):
        self.cli(state, "init", example=True)
        head = self.head(state)
        self.assertEqual(head["revision"], 0)
        self.assertTrue(exact_json(head["data"], self.example), "example data does not match the independent fixture")
        exported, path = self.export(state, head["revision_id"], "export-initial")
        self.assertEqual(exported["artifact_id"], head["artifact_id"])
        observed = assert_pdf_matches(self, path, self.example, self.layout, self.resources)
        return head, exported, observed

    def patch(self, state, operation_id, base, field, value, *, candidate=False, via_stdin=False):
        request = {"operation_id": operation_id,
                   "base_candidate_id" if candidate else "base_revision_id": base,
                   "changes": [{"sku": "SKU-A", "field": field, "value": value}]}
        return self.cli(state, "patch", request, via_stdin=via_stdin)

    def validate(self, state, operation_id, candidate):
        result = self.cli(state, "validate", {"operation_id": operation_id, "candidate_id": candidate["candidate_id"]})
        self.assertEqual(result["candidate_id"], candidate["candidate_id"])
        self.assertEqual(result["candidate_sha256"], candidate["candidate_sha256"])
        return result

    def test_custom_init_diagnostic_identifies_missing_field_and_repair_receipt(self):
        state = self.work / "custom-import-state"
        self.cli(state, "status", {"operation_id": "custom-import"}, expected_error="NOT_INITIALIZED")
        data = copy.deepcopy(self.example)
        assets = {}
        approved_assets = {}
        for record in data["products"]:
            name = record["image"]
            raw = self.resources.joinpath("assets", name).read_bytes()
            assets[name] = {"base64": base64.b64encode(raw).decode("ascii"), "sha256": hashlib.sha256(raw).hexdigest()}
            approved_assets[record["sku"]] = [name]
        request = {"operation_id": "custom-import", "data": data, "assets": assets, "approved_assets": approved_assets}
        bad = copy.deepcopy(request)
        del bad["data"]["products"][0]["spec"]
        response = self.cli(state, "init", bad, expected_error="INITIAL_VALIDATION_FAILED")
        self.assertTrue(response["error"]["correction_requires_new_operation_id"])
        details = response["error"]["diagnostics"][0]
        self.assertEqual((details["code"], details["path"], details["sku"], details["missing"]),
                         ("UNSUPPORTED_DOCUMENT", "/products/0", "SKU-A", ["spec"]))
        self.assertEqual(self.cli(state, "status", {"operation_id": "custom-import"})["receipt"], response)
        unknown = self.cli(state, "status", {"operation_id": "unseen-init"}, expected_error="OPERATION_UNKNOWN")
        self.assertEqual(unknown["error"]["next_action"], "retry_original_request_with_same_operation_id_if_known")
        self.cli(state, "inspect", expected_error="NOT_INITIALIZED")
        self.cli(state, "init", request, expected_error="OPERATION_ID_CONFLICT")
        repaired = self.cli(state, "init", {**request, "operation_id": "custom-import-corrected"})
        self.assertEqual(repaired["revision"], 0)
        head = self.head(state)
        self.assertEqual(head["reference"], {"kind": "revision", "id": repaired["revision_id"],
                                             "request_field": "base_revision_id"})
        self.assertTrue(exact_json(head["data"], self.example))

    def test_overflow_rejection_preserves_head_then_correction_exports_exact_pdf(self):
        state = self.work / "correction-state"
        initial, initial_export, initial_pdf = self.initialize(state)
        rejected_candidate = self.patch(state, "patch-overflow", initial["revision_id"], "description", "W" * 100)
        validation = self.validate(state, "validate-overflow", rejected_candidate)
        self.assertIs(validation["passed"], False, validation)
        self.assertTrue(any(item.get("code") in {"TEXT_OVERFLOW", "DESCRIPTION_OVERFLOW"}
                            for item in validation["diagnostics"]), validation)
        self.assertEqual(self.head(state), initial, "failed validation changed the committed public head")
        self.cli(state, "commit", {"operation_id": "commit-overflow", "candidate_id": rejected_candidate["candidate_id"],
                                   "validation_id": validation["validation_id"]}, expected_error="VALIDATION_FAILED")
        self.assertEqual(self.head(state), initial, "failed commit changed the committed public head")
        preserved, _ = self.export(state, initial["revision_id"], "export-after-rejection")
        self.assertEqual(preserved["sha256"], initial_export["sha256"])

        correction = self.patch(state, "patch-correction", rejected_candidate["candidate_id"], "description",
                                CORRECTED_DESCRIPTION, candidate=True, via_stdin=True)
        self.assertNotEqual(correction["candidate_sha256"], rejected_candidate["candidate_sha256"])
        approved = self.validate(state, "validate-correction", correction)
        self.assertIs(approved["passed"], True, approved)
        committed = self.cli(state, "commit", {"operation_id": "commit-correction", "candidate_id": correction["candidate_id"],
                                               "validation_id": approved["validation_id"]})
        self.assertEqual(committed["status"], "committed")
        self.assertEqual(committed["revision"], 1)
        expected = copy.deepcopy(self.example)
        next(record for record in expected["products"] if record["sku"] == "SKU-A")["description"] = CORRECTED_DESCRIPTION
        final_head = self.head(state)
        self.assertEqual(final_head["revision_id"], committed["revision_id"])
        self.assertTrue(exact_json(final_head["data"], expected))
        final_export, final_path = self.export(state, committed["revision_id"], "export-corrected")
        self.assertEqual(final_export["artifact_id"], committed["artifact_id"])
        final_pdf = assert_pdf_matches(self, final_path, expected, self.layout, self.resources)
        assert_card_preserved(self, initial_pdf, final_pdf, self.layout)

    def test_text_and_image_compose_in_both_orders_with_stale_evidence_and_retry(self):
        final_hashes = []
        for order in (("description", "image"), ("image", "description")):
            with self.subTest(order=order):
                state = self.work / ("compose-" + "-".join(order))
                initial, _, initial_pdf = self.initialize(state)
                values = {"description": CORRECTED_DESCRIPTION, "image": ALTERNATE_IMAGE}
                first = self.patch(state, "first-change", initial["revision_id"], order[0], values[order[0]], via_stdin=True)
                intermediate = self.validate(state, "validate-intermediate", first)
                self.assertIs(intermediate["passed"], True, intermediate)
                observed_candidate = self.cli(state, "inspect", {"candidate_id": first["candidate_id"]})
                expected_intermediate = copy.deepcopy(self.example)
                next(record for record in expected_intermediate["products"] if record["sku"] == "SKU-A")[order[0]] = values[order[0]]
                self.assertEqual(observed_candidate["candidate_id"], first["candidate_id"])
                self.assertEqual(observed_candidate["candidate_sha256"], first["candidate_sha256"])
                self.assertEqual(observed_candidate["base_revision_id"], initial["revision_id"])
                self.assertEqual(observed_candidate["head_revision_id"], initial["revision_id"])
                self.assertTrue(exact_json(observed_candidate["data"], expected_intermediate))
                self.assertEqual(self.head(state), initial, "intermediate re-observation must not publish the candidate")
                second = self.patch(state, "second-change", first["candidate_id"], order[1], values[order[1]], candidate=True)
                self.assertNotEqual(first["candidate_id"], second["candidate_id"])
                self.assertNotEqual(first["candidate_sha256"], second["candidate_sha256"])
                self.cli(state, "commit", {"operation_id": "commit-stale-evidence", "candidate_id": second["candidate_id"],
                                           "validation_id": intermediate["validation_id"]}, expected_error="VALIDATION_STALE")
                self.assertEqual(self.head(state), initial, "stale validation changed the head")
                final_validation = self.validate(state, "validate-composed", second)
                self.assertIs(final_validation["passed"], True, final_validation)
                self.assertNotEqual(final_validation["validation_id"], intermediate["validation_id"])
                commit_request = {"operation_id": "commit-with-lost-response", "candidate_id": second["candidate_id"],
                                  "validation_id": final_validation["validation_id"]}
                # The response is really discarded; this is a delivery-loss
                # simulation after success, not a hard-exit test mid-commit.
                self.cli(state, "commit", commit_request, discard_response=True)
                published = self.head(state)
                self.assertEqual(published["revision"], 1)
                self.assertEqual(published["reference"], {"kind": "revision", "id": published["revision_id"],
                                                          "request_field": "base_revision_id"})
                self.assertEqual(published["candidate_id"], second["candidate_id"])
                status = self.cli(state, "status", {"operation_id": commit_request["operation_id"]})
                receipt = status["receipt"]
                self.assertEqual(receipt["status"], "committed")
                self.assertEqual(receipt["revision"], 1)
                retried = self.cli(state, "commit", commit_request)
                self.assertEqual(retried, receipt, "identical retry must return the original public receipt")
                self.assertEqual(self.head(state), published, "retry created another revision or changed data")
                different_payload = {**commit_request, "candidate_id": first["candidate_id"],
                                     "validation_id": intermediate["validation_id"]}
                self.cli(state, "commit", different_payload, expected_error="OPERATION_ID_CONFLICT")
                self.assertEqual(self.head(state), published)
                self.assertEqual(self.cli(state, "status", {"operation_id": commit_request["operation_id"]})["receipt"], receipt)
                self.cli(state, "commit", {**commit_request, "operation_id": "new-operation-old-base"}, expected_error="STALE_REVISION")
                self.assertEqual(self.head(state), published)

                expected = copy.deepcopy(self.example)
                target = next(record for record in expected["products"] if record["sku"] == "SKU-A")
                target.update(values)
                self.assertTrue(exact_json(published["data"], expected))
                exported, path = self.export(state, published["revision_id"], "export-composed")
                self.assertEqual(exported["artifact_id"], published["artifact_id"])
                pdf = assert_pdf_matches(self, path, expected, self.layout, self.resources)
                assert_card_preserved(self, initial_pdf, pdf, self.layout)
                final_hashes.append(exported["sha256"])
        self.assertEqual(len(final_hashes), 2)
        self.assertEqual(final_hashes[0], final_hashes[1], "composition order changed the final deterministic PDF")

    def test_guarded_text_boundaries_reject_then_repair_without_clipping(self):
        """Adjacent line/token boundaries, including actual ascenders/descenders.

        These fixed values are intentional regression expectations for the
        pinned font and fixed frames, not an adaptive search for a passing case.
        Every edit, validation, commit and export crosses the public process API.
        """
        state = self.work / "guarded-text-boundaries"
        current, current_export, initial_pdf = self.initialize(state)
        expected = copy.deepcopy(self.example)
        pairs = (
            ("description-lines", "description", "\n".join(["Agj 한글"] * 6),
             "\n".join(["Agj 한글"] * 5), 5),
            ("description-token", "description", "W" * 26, "W" * 25, 1),
            ("spec-lines", "spec", "Agj 한글\nAgj 한글\nAgj 한글",
             "Agj 한글\nAgj 한글", 2),
        )
        for case_id, field, blocked, allowed, expected_lines in pairs:
            with self.subTest(boundary=case_id):
                invalid = self.patch(state, case_id + "-overflow", current["revision_id"], field, blocked)
                failed = self.validate(state, case_id + "-validate-failed", invalid)
                self.assertIs(failed["passed"], False, failed)
                diagnostics = [item for item in failed["diagnostics"]
                               if item.get("sku") == "SKU-A" and item.get("field") == field
                               and item.get("code") in {"TEXT_OVERFLOW", "DESCRIPTION_OVERFLOW"}]
                self.assertTrue(diagnostics, failed)
                self.assertTrue(all(item.get("slot_id") == "card-A" for item in diagnostics), failed)
                self.cli(state, "commit", {"operation_id": case_id + "-commit-failed",
                                           "candidate_id": invalid["candidate_id"],
                                           "validation_id": failed["validation_id"]},
                         expected_error="VALIDATION_FAILED")
                self.assertEqual(self.head(state), current, "rejected boundary changed the committed state")
                preserved, _ = self.export(state, current["revision_id"], case_id + "-export-preserved")
                self.assertEqual(preserved["sha256"], current_export["sha256"])

                fixed = self.patch(state, case_id + "-repair", invalid["candidate_id"], field, allowed, candidate=True)
                approved = self.validate(state, case_id + "-validate-repaired", fixed)
                self.assertIs(approved["passed"], True, approved)
                committed = self.cli(state, "commit", {"operation_id": case_id + "-commit-repaired",
                                                        "candidate_id": fixed["candidate_id"],
                                                        "validation_id": approved["validation_id"]})
                self.assertEqual(committed["revision"], current["revision"] + 1)
                next(record for record in expected["products"] if record["sku"] == "SKU-A")[field] = allowed
                current = self.head(state)
                self.assertTrue(exact_json(current["data"], expected))
                current_export, path = self.export(state, current["revision_id"], case_id + "-export-repaired")
                observed = assert_pdf_matches(self, path, expected, self.layout, self.resources)
                self.assertEqual(len(observed["ink_checks"]), 10)
                assert_card_preserved(self, initial_pdf, observed, self.layout)
                # Whole-text equality ignores whitespace for PDF extraction,
                # so explicitly verify the requested LF layout survives too.
                x0, x1 = 20 * 72 / 25.4, 90 * 72 / 25.4
                top, bottom = ((95, 118) if field == "description" else (137, 146))
                rows = {round(char["box"][1], 2) for char in observed["pages"][0]["chars"]
                        if char["text"].strip() and x0 <= (char["box"][0] + char["box"][2]) / 2 <= x1
                        and top * 72 / 25.4 <= (char["box"][1] + char["box"][3]) / 2 <= bottom * 72 / 25.4}
                self.assertEqual(len(rows), expected_lines, "linebreaks were collapsed or extra wrapping occurred")

    def test_slot_swap_composes_with_edits_overflow_repair_and_commit_retry(self):
        state = self.work / "swap-repair-state"
        initial, initial_export, initial_pdf = self.initialize(state)
        self.assertEqual(initial["slot_assignments"], DEFAULT_SLOTS)
        text_candidate = self.patch(state, "swap-prepare-text", initial["revision_id"], "description", CORRECTED_DESCRIPTION)
        prepared = self.patch(state, "swap-prepare-image", text_candidate["candidate_id"], "image", ALTERNATE_IMAGE, candidate=True)
        expected_data = copy.deepcopy(self.example)
        target = next(record for record in expected_data["products"] if record["sku"] == "SKU-A")
        target.update(description=CORRECTED_DESCRIPTION, image=ALTERNATE_IMAGE)
        pre_swap_validation = self.validate(state, "validate-before-swap", prepared)
        self.assertIs(pre_swap_validation["passed"], True, pre_swap_validation)
        observed_before = self.cli(state, "inspect", {"candidate_id": prepared["candidate_id"]})
        self.assertTrue(exact_json(observed_before["data"], expected_data))
        self.assertEqual(observed_before["slot_assignments"], DEFAULT_SLOTS)

        swap_request = {"operation_id": "swap-layout", "base_candidate_id": prepared["candidate_id"],
                        "slot_ids": ["card-A", "card-B"]}
        swapped = self.cli(state, "swap-slots", swap_request)
        self.assertEqual(swapped["slot_assignments"], SWAPPED_SLOTS)
        self.assertNotEqual(swapped["candidate_sha256"], prepared["candidate_sha256"])
        observed_swap = self.cli(state, "inspect", {"candidate_id": swapped["candidate_id"]})
        self.assertEqual(observed_swap["candidate_id"], swapped["candidate_id"])
        self.assertEqual(observed_swap["candidate_sha256"], swapped["candidate_sha256"])
        self.assertEqual(observed_swap["base_revision_id"], initial["revision_id"])
        self.assertEqual(observed_swap["head_revision_id"], initial["revision_id"])
        self.assertEqual(observed_swap["slot_assignments"], SWAPPED_SLOTS)
        self.assertTrue(exact_json(observed_swap["data"], expected_data), "slot exchange must not rewrite product data")
        self.assertEqual(observed_before["data_sha256"], observed_swap["data_sha256"])
        self.assertEqual(self.cli(state, "swap-slots", swap_request), swapped, "same request must not swap a second time")
        self.cli(state, "swap-slots", {**swap_request, "base_candidate_id": text_candidate["candidate_id"]},
                 expected_error="OPERATION_ID_CONFLICT")
        self.assertEqual(self.cli(state, "inspect", {"candidate_id": swapped["candidate_id"]}), observed_swap)
        self.assertEqual(self.head(state), initial)
        self.cli(state, "commit", {"operation_id": "commit-old-slot-evidence", "candidate_id": swapped["candidate_id"],
                                   "validation_id": pre_swap_validation["validation_id"]}, expected_error="VALIDATION_STALE")
        self.assertEqual(self.head(state), initial)

        overflow = self.patch(state, "swapped-overflow", swapped["candidate_id"], "description", "W" * 100, candidate=True)
        invalid_observation = self.cli(state, "inspect", {"candidate_id": overflow["candidate_id"]})
        self.assertEqual(invalid_observation["slot_assignments"], SWAPPED_SLOTS)
        invalid_target = next(record for record in invalid_observation["data"]["products"] if record["sku"] == "SKU-A")
        self.assertEqual(invalid_target["image"], ALTERNATE_IMAGE)
        failed = self.validate(state, "validate-swapped-overflow", overflow)
        self.assertIs(failed["passed"], False, failed)
        overflow_diagnostics = [item for item in failed["diagnostics"]
                                if item.get("code") in {"TEXT_OVERFLOW", "DESCRIPTION_OVERFLOW"}
                                and item.get("sku") == "SKU-A" and item.get("field") == "description"]
        self.assertTrue(overflow_diagnostics, failed)
        self.assertTrue(all(item.get("slot_id") == "card-B" for item in overflow_diagnostics),
                        "overflow feedback must identify SKU-A's new physical slot")
        self.assertEqual(self.head(state), initial)
        self.cli(state, "commit", {"operation_id": "commit-swapped-overflow", "candidate_id": overflow["candidate_id"],
                                   "validation_id": failed["validation_id"]}, expected_error="VALIDATION_FAILED")
        self.assertEqual(self.head(state), initial)
        preserved, _ = self.export(state, initial["revision_id"], "export-after-swap-failure")
        self.assertEqual(preserved["sha256"], initial_export["sha256"], "rejected swapped candidate changed the old committed PDF")

        corrected = self.patch(state, "repair-swapped-description", overflow["candidate_id"], "description", CORRECTED_DESCRIPTION, candidate=True)
        corrected_observation = self.cli(state, "inspect", {"candidate_id": corrected["candidate_id"]})
        self.assertEqual(corrected_observation["slot_assignments"], SWAPPED_SLOTS)
        self.assertTrue(exact_json(corrected_observation["data"], expected_data), "repair lost the approved image or changed another field")
        approved = self.validate(state, "validate-repaired-swap", corrected)
        self.assertIs(approved["passed"], True, approved)
        commit_request = {"operation_id": "commit-swap-response-lost", "candidate_id": corrected["candidate_id"],
                          "validation_id": approved["validation_id"]}
        self.cli(state, "commit", commit_request, discard_response=True)
        published = self.head(state)
        self.assertEqual(published["revision"], 1)
        self.assertEqual(published["slot_assignments"], SWAPPED_SLOTS)
        self.assertTrue(exact_json(published["data"], expected_data))
        receipt = self.cli(state, "status", {"operation_id": commit_request["operation_id"]})["receipt"]
        self.assertEqual(receipt["status"], "committed")
        self.assertEqual(receipt["revision"], 1)
        self.assertEqual(self.cli(state, "commit", commit_request), receipt)
        self.assertEqual(self.head(state), published, "lost-response retry must not commit or swap again")
        self.assertEqual(self.cli(state, "inspect", {"revision_id": published["revision_id"]})["slot_assignments"], SWAPPED_SLOTS)

        reference = receipt["reference"]
        self.assertEqual(reference, {"kind": "revision", "id": published["revision_id"],
                                     "request_field": "base_revision_id"})
        follow_up = self.cli(state, "patch", {"operation_id": "edit-from-commit-reference",
                                             reference["request_field"]: reference["id"],
                                             "changes": [{"sku": "SKU-A", "field": "spec", "value": "280 ml"}]})
        follow_up_view = self.cli(state, "inspect", {"candidate_id": follow_up["candidate_id"]}, via_stdin=True)
        self.assertEqual(follow_up_view["candidate_id"], follow_up["candidate_id"])
        self.assertEqual(follow_up_view["base_revision_id"], published["revision_id"])
        self.assertEqual(follow_up_view["slot_assignments"], SWAPPED_SLOTS)
        follow_up_data = copy.deepcopy(expected_data)
        next(record for record in follow_up_data["products"] if record["sku"] == "SKU-A")["spec"] = "280 ml"
        self.assertTrue(exact_json(follow_up_view["data"], follow_up_data))
        self.assertEqual(self.head(state), published)

        exported, final_path = self.export(state, published["revision_id"], "export-repaired-swap")
        self.assertEqual(exported["artifact_id"], published["artifact_id"])
        final_pdf = assert_pdf_matches(self, final_path, expected_data, self.layout, self.resources,
                                       slot_assignments=SWAPPED_SLOTS, slot_origins_mm=SLOT_ORIGINS_MM)
        assert_card_translated(self, initial_pdf, final_pdf,
                               before_origin_mm=SLOT_ORIGINS_MM["card-B"], after_origin_mm=SLOT_ORIGINS_MM["card-A"], sku="SKU-B")


if __name__ == "__main__":
    unittest.main()
