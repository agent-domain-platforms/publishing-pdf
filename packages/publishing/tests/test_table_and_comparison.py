"""Two synthetic public-process workflows, not agent-adoption experiments.

The CLI helpers are adopted without importing their TestCase into this module's
discovery namespace. Table expectations are fixed here, independently of engine
metrics and renderer resources. SQLite reads only inspect absence of provisional
domain objects; every domain operation is performed by a fresh public CLI.
"""

from __future__ import annotations

from contextlib import closing
import copy
import math
from pathlib import Path
import sqlite3
import unittest

try:
    from . import test_public_workflows as workflows
    from . import pdf_oracle
except ImportError:
    import test_public_workflows as workflows
    import pdf_oracle


PT_PER_MM = 72 / 25.4
TABLE_PROFILE = "catalog-table-a4@1"
TABLE_FIELDS = ("id", "name", "price", "spec")
TABLE_COLUMNS_MM = (15, 43, 109, 139, 195)
TABLE_HEADERS = ("ID", "Name", "Price", "Spec")
TABLE_ROWS_PER_PAGE = 11


def synthetic_table():
    rows = [
        {"id": f"ROW-{index:02}", "name": f"Sample item {index:02}",
         "price": str(10000 + index), "spec": f"{index} units"}
        for index in range(1, 12)
    ]
    # A natural wrapped line and an explicit source break must both survive.
    rows[3]["name"] = " ".join(["sample"] * 15)
    rows[4]["spec"] = "line one\nline two"
    return {"schema_version": 1, "rows": rows}


def price_snapshots():
    before = {"schema_version": 1, "rows": [
        {"id": "Item-001", "name": "Cup, blue", "price": "001490", "spec": "250 ml"},
        {"id": "007", "name": "Moss tray", "price": "002690", "spec": 'Glaze "fern"'},
        {"id": "item_003", "name": "Field bowl", "price": "000325", "spec": "300 ml"},
    ]}
    after = copy.deepcopy(before)
    after["rows"][1]["price"] = "000790"
    return before, after


def independent_pagination(data, original=None):
    pages = {row["id"]: index // TABLE_ROWS_PER_PAGE + 1 for index, row in enumerate(data["rows"])}
    old = {} if original is None else {row["id"]: index // TABLE_ROWS_PER_PAGE + 1
                                      for index, row in enumerate(original["rows"])}
    return {"page_count": math.ceil(len(data["rows"]) / TABLE_ROWS_PER_PAGE), "row_pages": pages,
            "moved_rows": [{"row_id": row["id"], "from_page": old[row["id"]], "to_page": pages[row["id"]]}
                           for row in data["rows"] if row["id"] in old and old[row["id"]] != pages[row["id"]]]}


def staged_inventory(state):
    """Read-only persistence witness; do not import any store/engine code."""
    uri = (Path(state) / "state.sqlite3").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as database:
        entries = database.execute(
            "SELECT kind,id,payload_hash FROM entries WHERE kind IN "
            "('candidate','validation','artifact','revision') ORDER BY kind,id"
        ).fetchall()
        blobs = database.execute("SELECT digest FROM blobs ORDER BY digest").fetchall()
    return entries, blobs


def assert_table_pdf(test, path, data):
    """Check every visible cell, repeated header, exact row/page order and bounds.

    Field strings and page numbers come only from the explicit test data and
    fixed geometry below. No validation metrics or production modules are read.
    Full document text equality also catches duplicated or stray body strings.
    """
    import pdfplumber

    observed_pages = {}
    expected_count = math.ceil(len(data["rows"]) / TABLE_ROWS_PER_PAGE)
    with pdfplumber.open(str(path)) as document:
        test.assertEqual(len(document.pages), expected_count)
        for page_number, page in enumerate(document.pages, 1):
            test.assertAlmostEqual(page.width, 210 * PT_PER_MM, delta=0.2)
            test.assertAlmostEqual(page.height, 297 * PT_PER_MM, delta=0.2)
            test.assertEqual(page.rotation, 0)
            test.assertEqual(len(page.images), 0, "table profile must not gain unrelated images")
            rows = data["rows"][(page_number - 1) * 11:page_number * 11]

            def chars_in(left, top, right, bottom):
                bounds = [value * PT_PER_MM for value in (left, top, right, bottom)]
                return [char for char in page.chars
                        if bounds[0] <= (char["x0"] + char["x1"]) / 2 <= bounds[2]
                        and bounds[1] <= (char["top"] + char["bottom"]) / 2 <= bounds[3]]

            for column, header in enumerate(TABLE_HEADERS):
                chars = chars_in(TABLE_COLUMNS_MM[column], 28, TABLE_COLUMNS_MM[column + 1], 38)
                test.assertEqual(pdf_oracle.normalized_pdf_text("".join(char["text"] for char in chars)), header)
            for row_index, row in enumerate(rows):
                row_top = 38 + 20 * row_index
                for column, field in enumerate(TABLE_FIELDS):
                    left, right = TABLE_COLUMNS_MM[column:column + 2]
                    chars = chars_in(left, row_top, right, row_top + 20)
                    actual = "".join(char["text"] for char in chars)
                    test.assertEqual(pdf_oracle.normalized_pdf_text(actual), pdf_oracle.normalized_pdf_text(row[field]),
                                     f"{row['id']}.{field}: missing, duplicated, moved or altered text")
                    visible = [char for char in chars if char["text"].strip()]
                    test.assertTrue(visible, f"{row['id']}.{field}: empty PDF observation")
                    bounds = [min(char["x0"] for char in visible), min(char["top"] for char in visible),
                              max(char["x1"] for char in visible), max(char["bottom"] for char in visible)]
                    allowed = [value * PT_PER_MM for value in (left + 2, row_top + 2, right - 2, row_top + 18)]
                    test.assertGreaterEqual(bounds[0], allowed[0] - 0.1, (row["id"], field, bounds))
                    test.assertGreaterEqual(bounds[1], allowed[1] - 0.1, (row["id"], field, bounds))
                    test.assertLessEqual(bounds[2], allowed[2] + 0.1, (row["id"], field, bounds))
                    test.assertLessEqual(bounds[3], allowed[3] + 0.1, (row["id"], field, bounds))
                observed_pages[row["id"]] = page_number
            expected_text = ("CATALOG TABLE" + "".join(TABLE_HEADERS)
                             + "".join(row[field] for row in rows for field in TABLE_FIELDS)
                             + f"Page {page_number} / {expected_count}")
            test.assertEqual(pdf_oracle.normalized_pdf_text("".join(char["text"] for char in page.chars)),
                             pdf_oracle.normalized_pdf_text(expected_text), "unexpected or omitted page text")
    test.assertEqual(observed_pages, independent_pagination(data)["row_pages"])
    return observed_pages


class TableAndComparisonWorkflows(unittest.TestCase):
    # Adopt only non-test helpers. Inheritance would rerun unrelated workflows;
    # a direct TestCase import would also be collected by unittest discovery.
    setUpClass = classmethod(workflows.PublicCliWorkflows.setUpClass.__func__)
    setUp = workflows.PublicCliWorkflows.setUp
    _cleanup = workflows.PublicCliWorkflows._cleanup
    cli = workflows.PublicCliWorkflows.cli
    head = workflows.PublicCliWorkflows.head
    export = workflows.PublicCliWorkflows.export
    initialize = workflows.PublicCliWorkflows.initialize
    patch = workflows.PublicCliWorkflows.patch
    validate = workflows.PublicCliWorkflows.validate

    def test_row_move_preserves_cells_across_pages_and_requires_exact_validation(self):
        state = self.work / "row-move"
        original = synthetic_table()
        original["rows"].append({"id": "ROW-12", "name": "Field stand", "price": "000925", "spec": "75 mm"})
        initial = self.cli(state, "init", {"operation_id": "init", "profile": TABLE_PROFILE, "data": original})
        _, before_pdf = self.export(state, initial["revision_id"], "before")
        before_hash = workflows.file_sha256(before_pdf)
        self.assertEqual(assert_table_pdf(self, before_pdf, original)["ROW-12"], 2)
        inventory = staged_inventory(state)

        request = {"operation_id": "move", "base_revision_id": initial["revision_id"],
                   "row_id": "ROW-12", "before_id": "ROW-01"}
        refusals = [
            ("unknown-source", {"row_id": "ROW-99"}, "ROW_UNKNOWN", "/row_id"),
            ("unknown-anchor", {"before_id": "ROW-99"}, "ROW_UNKNOWN", "/before_id"),
            ("self-anchor", {"before_id": "ROW-12"}, "INVALID_MOVE_ANCHOR", "/before_id"),
            ("already-before", {"row_id": "ROW-01", "before_id": "ROW-02"}, "ROW_ORDER_UNCHANGED", "/before_id"),
        ]
        for operation, patch, code, path in refusals:
            with self.subTest(operation=operation):
                response = self.cli(state, "move-row", {**request, **patch, "operation_id": operation}, expected_error=code)
                self.assertEqual(response["error"]["path"], path)
                self.assertNotIn("candidate_id", response)
        self.assertEqual(staged_inventory(state), inventory)
        self.assertEqual(self.head(state)["head_revision_id"], initial["revision_id"])

        moved = self.cli(state, "move-row", request)
        self.assertEqual(self.cli(state, "move-row", request, via_stdin=True), moved)
        self.assertEqual(self.cli(state, "status", {"operation_id": "move"})["receipt"], moved)
        self.cli(state, "move-row", {**request, "before_id": "ROW-02"}, expected_error="OPERATION_ID_CONFLICT")
        expected = {**original, "rows": [original["rows"][-1], *original["rows"][:-1]]}
        self.assertEqual(self.cli(state, "inspect", {"candidate_id": moved["candidate_id"]})["data"], expected)
        self.assertEqual(self.head(state)["head_revision_id"], initial["revision_id"])

        checked = self.validate(state, "check-move", moved)
        self.assertIs(checked["passed"], True)
        self.assertEqual(checked["pagination"], independent_pagination(expected, original))
        self.assertEqual(checked["pagination"]["moved_rows"], [
            {"row_id": "ROW-12", "from_page": 2, "to_page": 1},
            {"row_id": "ROW-11", "from_page": 1, "to_page": 2},
        ])
        ref = moved["reference"]
        later = self.cli(state, "move-row", {"operation_id": "move-down", ref["request_field"]: ref["id"],
                                            "row_id": "ROW-01", "before_id": "ROW-05"})
        later_data = self.cli(state, "inspect", {"candidate_id": later["candidate_id"]})["data"]
        self.assertEqual([row["id"] for row in later_data["rows"]][:6],
                         ["ROW-12", "ROW-02", "ROW-03", "ROW-04", "ROW-01", "ROW-05"])
        self.cli(state, "commit", {"operation_id": "wrong-validation", "candidate_id": later["candidate_id"],
                                   "validation_id": checked["validation_id"]}, expected_error="VALIDATION_STALE")
        self.cli(state, "commit", {"operation_id": "missing-candidate", "candidate_id": "cand-" + "0" * 64,
                                   "validation_id": checked["validation_id"]}, expected_error="CANDIDATE_UNKNOWN")
        self.assertEqual(self.head(state)["head_revision_id"], initial["revision_id"])
        self.assertEqual(workflows.file_sha256(before_pdf), before_hash)

        request_commit = {"operation_id": "commit-move", "candidate_id": moved["candidate_id"],
                          "validation_id": checked["validation_id"]}
        edition = self.cli(state, "commit", request_commit)
        self.assertEqual(edition["revision"], 1)
        self.assertEqual(self.cli(state, "commit", request_commit), edition)
        self.assertEqual(self.head(state)["data"], expected)
        exported, after_pdf = self.export(state, edition["revision_id"], "after")
        self.assertEqual(exported["artifact_id"], checked["artifact_id"])
        self.assertEqual(exported["sha256"], checked["metrics"]["pdf_sha256"])
        self.assertEqual(assert_table_pdf(self, after_pdf, expected), checked["pagination"]["row_pages"])
        self.assertEqual(workflows.file_sha256(before_pdf), before_hash)
        self.cli(state, "move-row", {**request, "operation_id": "stale-base"}, expected_error="STALE_REVISION")
        self.assertEqual(self.head(state)["head_revision_id"], edition["revision_id"])

    def test_planned_price_change_round_trips_to_exact_pdf_and_replays(self):
        state = self.work / "price-plan"
        before, after = price_snapshots()
        initial = self.cli(state, "init", {"operation_id": "init", "profile": TABLE_PROFILE, "data": before})
        old_export, old_pdf = self.export(state, initial["revision_id"], "before")
        assert_table_pdf(self, old_pdf, before)
        inventory = staged_inventory(state)

        request = {"operation_id": "plan", "base_revision_id": initial["revision_id"], "before": before, "after": after}
        plan = self.cli(state, "plan-table-edits", request)
        self.assertEqual(plan["base_revision_id"], initial["revision_id"])
        self.assertEqual(plan["reference"], initial["reference"])
        self.assertEqual(plan["changed_cells"], 1)
        self.assertEqual(plan["edits"], [{"row_id": "007", "changes": {"price": "000790"}}])
        self.assertEqual(self.cli(state, "plan-table-edits", request, via_stdin=True), plan)
        self.assertEqual(self.cli(state, "status", {"operation_id": "plan"})["receipt"], plan)
        self.cli(state, "plan-table-edits", {**request, "after": before}, expected_error="OPERATION_ID_CONFLICT")
        self.assertEqual(staged_inventory(state), inventory)
        self.assertEqual(self.head(state)["head_revision_id"], initial["revision_id"])

        ref = plan["reference"]
        edit = {"operation_id": "apply-price", ref["request_field"]: ref["id"], **plan["edits"][0]}
        candidate = self.cli(state, "edit-row", edit)
        self.assertEqual(self.cli(state, "edit-row", edit), candidate)
        self.assertEqual(self.cli(state, "inspect", {"candidate_id": candidate["candidate_id"]})["data"], after)
        validation = self.validate(state, "validate-price", candidate)
        self.assertIs(validation["passed"], True)
        self.assertEqual(validation["pagination"], independent_pagination(after, before))
        commit = {"operation_id": "commit-price", "candidate_id": candidate["candidate_id"],
                  "validation_id": validation["validation_id"]}
        edition = self.cli(state, "commit", commit)
        self.assertEqual(self.cli(state, "commit", commit), edition)
        self.assertEqual(self.head(state)["data"], after)
        exported, path = self.export(state, edition["revision_id"], "after")
        self.assertEqual(exported["artifact_id"], validation["artifact_id"])
        self.assertEqual(exported["sha256"], validation["metrics"]["pdf_sha256"])
        assert_table_pdf(self, path, after)
        self.assertEqual(workflows.file_sha256(old_pdf), old_export["sha256"])

        self.assertEqual(self.cli(state, "plan-table-edits", request), plan)
        self.cli(state, "plan-table-edits", {**request, "operation_id": "stale-plan"}, expected_error="STALE_REVISION")
        self.cli(state, "edit-row", {**edit, "operation_id": "stale-apply"}, expected_error="STALE_REVISION")
        self.assertEqual(self.head(state)["head_revision_id"], edition["revision_id"])

    def test_table_edit_plan_rejects_identity_and_base_changes_without_staging(self):
        state = self.work / "blocked-plan"
        before, after = price_snapshots()
        initial = self.cli(state, "init", {"operation_id": "init", "profile": TABLE_PROFILE, "data": before})
        exported, old_pdf = self.export(state, initial["revision_id"], "before")
        previous = staged_inventory(state)
        rows = after["rows"]
        request = {"base_revision_id": initial["revision_id"], "before": before, "after": after}

        cases = [
            ("duplicate", "DUPLICATE_ROW_ID", {"after": {**after, "rows": [*rows, rows[1]]}}),
            ("deleted", "ROW_DELETED", {"after": {**after, "rows": [rows[0], rows[2]]}}),
            ("reordered", "ROW_ORDER_CHANGED", {"after": {**after, "rows": [rows[1], rows[0], rows[2]]}}),
            ("added", "ROW_ADDED", {"after": {**after, "rows": [*rows, {**rows[1], "id": "new"}]}}),
            ("wrong-base", "TABLE_BASE_MISMATCH", {"before": after}),
            ("numeric-price", "INVALID_ROW_VALUE", {"after": {**after, "rows": [
                rows[0], {**rows[1], "price": 790}, rows[2]
            ]}}),
        ]
        for label, code, changes in cases:
            with self.subTest(label=label):
                reply = self.cli(state, "plan-table-edits", {**request, **changes, "operation_id": label},
                                 expected_error=code)
                self.assertNotIn("edits", reply)
                self.assertEqual(staged_inventory(state), previous)
                self.assertEqual(self.head(state)["head_revision_id"], initial["revision_id"])
                self.assertEqual(workflows.file_sha256(old_pdf), exported["sha256"])

        no_change = self.cli(state, "plan-table-edits", {**request, "after": before, "operation_id": "no-change"})
        self.assertEqual((no_change["changed_cells"], no_change["edits"]), (0, []))
        multiple = self.cli(state, "plan-table-edits", {**request, "operation_id": "multiple", "after": {
            **after, "rows": [rows[0], {**rows[1], "spec": "300 ml"}, {**rows[2], "price": "000326"}],
        }})
        self.assertEqual(multiple["changed_cells"], 3)
        self.assertEqual(multiple["edits"], [
            {"row_id": "007", "changes": {"price": "000790", "spec": "300 ml"}},
            {"row_id": "item_003", "changes": {"price": "000326"}},
        ])
        self.assertEqual(staged_inventory(state), previous)

    def test_table_insert_moves_row_then_overflow_repair_commits_exact_multipage_pdf(self):
        state = self.work / "catalog-table"
        original = synthetic_table()
        self.cli(state, "init", {"operation_id": "table-init", "profile": TABLE_PROFILE, "data": original})
        initial = self.head(state)
        self.assertTrue(pdf_oracle.exact_json(initial["data"], original))
        self.assertEqual(initial["profile"], TABLE_PROFILE)
        self.assertEqual(initial["pagination"], independent_pagination(original))
        first_export, first_path = self.export(state, initial["revision_id"], "table-original-export")
        original_pages = assert_table_pdf(self, first_path, original)

        inserted = {"id": "ROW-00", "name": "Inserted sample", "price": "001500", "spec": "20 units"}
        insert_request = {"operation_id": "table-insert", "base_revision_id": initial["revision_id"],
                          "row": inserted, "before_id": "ROW-01"}
        candidate = self.cli(state, "insert-row", insert_request)
        self.assertEqual(self.cli(state, "insert-row", insert_request), candidate)
        self.cli(state, "insert-row", {**insert_request, "before_id": "ROW-02"},
                 expected_error="OPERATION_ID_CONFLICT")
        self.cli(state, "insert-row", {**insert_request, "operation_id": "table-duplicate-id",
                                       "base_revision_id": initial["revision_id"], "row": original["rows"][0]},
                 expected_error="DUPLICATE_ROW_ID")
        expected = copy.deepcopy(original)
        expected["rows"].insert(0, copy.deepcopy(inserted))
        view = self.cli(state, "inspect", {"candidate_id": candidate["candidate_id"]})
        self.assertTrue(pdf_oracle.exact_json(view["data"], expected))
        self.assertEqual(self.head(state), initial)
        insertion_validation = self.validate(state, "table-validate-insertion", candidate)
        self.assertIs(insertion_validation["passed"], True, insertion_validation)
        self.assertEqual(insertion_validation["pagination"], independent_pagination(expected, original))
        self.assertEqual(insertion_validation["pagination"]["moved_rows"],
                         [{"row_id": "ROW-11", "from_page": 1, "to_page": 2}])

        invalid = self.cli(state, "edit-row", {"operation_id": "table-too-wide",
                                               "base_candidate_id": candidate["candidate_id"],
                                               "row_id": "ROW-00", "changes": {"name": "W" * 100}})
        failed = self.validate(state, "table-validate-too-wide", invalid)
        self.assertIs(failed["passed"], False, failed)
        self.assertNotIn("pagination", failed, "failed geometry must not masquerade as verified pagination")
        self.assertTrue(any(item.get("code") == "TABLE_TEXT_OVERFLOW" and item.get("row_id") == "ROW-00"
                            and item.get("field") == "name" for item in failed["diagnostics"]), failed)
        self.cli(state, "commit", {"operation_id": "table-commit-failed", "candidate_id": invalid["candidate_id"],
                                   "validation_id": failed["validation_id"]}, expected_error="VALIDATION_FAILED")
        self.assertEqual(self.head(state), initial)
        unchanged, _ = self.export(state, initial["revision_id"], "table-export-after-errors")
        self.assertEqual(unchanged["sha256"], first_export["sha256"])

        expected["rows"][0]["name"] = "Approved inserted item"
        repaired = self.cli(state, "edit-row", {"operation_id": "table-repair",
                                                "base_candidate_id": invalid["candidate_id"], "row_id": "ROW-00",
                                                "changes": {"name": expected["rows"][0]["name"]}})
        self.cli(state, "commit", {"operation_id": "table-stale-evidence", "candidate_id": repaired["candidate_id"],
                                   "validation_id": insertion_validation["validation_id"]}, expected_error="VALIDATION_STALE")
        self.assertEqual(self.head(state), initial)
        valid = self.validate(state, "table-validate-repair", repaired)
        self.assertIs(valid["passed"], True, valid)
        self.assertEqual(valid["pagination"], independent_pagination(expected, original))
        commit_request = {"operation_id": "table-commit", "candidate_id": repaired["candidate_id"],
                          "validation_id": valid["validation_id"]}
        self.cli(state, "commit", commit_request, discard_response=True)
        receipt = self.cli(state, "status", {"operation_id": "table-commit"})["receipt"]
        self.assertEqual(self.cli(state, "commit", commit_request), receipt)
        current = self.head(state)
        self.assertEqual(current["revision"], 1)
        self.assertTrue(pdf_oracle.exact_json(current["data"], expected))
        self.assertEqual(current["data"]["rows"][1:], original["rows"], "non-target row data changed")
        self.assertEqual(current["pagination"], independent_pagination(expected, original))
        self.cli(state, "edit-row", {"operation_id": "table-old-head", "base_revision_id": initial["revision_id"],
                                    "row_id": "ROW-01", "changes": {"name": "Stale change"}}, expected_error="STALE_REVISION")
        self.assertEqual(self.head(state), current)
        _, final_path = self.export(state, current["revision_id"], "table-final-export")
        final_pages = assert_table_pdf(self, final_path, expected)
        self.assertEqual((original_pages["ROW-11"], final_pages["ROW-11"]), (1, 2))
        preserved, preserved_path = self.export(state, initial["revision_id"], "table-historical-export")
        self.assertEqual(preserved["sha256"], first_export["sha256"])
        assert_table_pdf(self, preserved_path, original)

    def test_budgeted_comparison_preserves_state_and_only_selection_stages_candidate(self):
        state = self.work / "comparison"
        initial, first_export, initial_pdf = self.initialize(state)
        prepared = self.patch(state, "comparison-prepare-image", initial["revision_id"], "image", workflows.ALTERNATE_IMAGE)
        before_inventory = staged_inventory(state)
        approved_text = "A comfortable sample cup for everyday use."
        request = {"operation_id": "compare-budgeted", "base_candidate_id": prepared["candidate_id"], "sku": "SKU-A",
                   "descriptions": [{"id": "too-wide", "text": "W" * 100}, {"id": "approved", "text": approved_text}],
                   "placements": ["keep", "swap"], "budget": 3}
        compared = self.cli(state, "compare-layouts", request)
        self.assertEqual(compared["counts"], {"total": 4, "executed": 3, "passed": 1, "rejected": 2, "unexecuted": 1})
        self.assertEqual([(trial["description_id"], trial["placement"], trial["status"]) for trial in compared["trials"]],
                         [("too-wide", "keep", "rejected"), ("too-wide", "swap", "rejected"),
                          ("approved", "keep", "passed"), ("approved", "swap", "unexecuted")])
        self.assertEqual(staged_inventory(state), before_inventory, "probing stored a candidate, validation or artifact")
        self.assertEqual(self.cli(state, "compare-layouts", request), compared)
        self.cli(state, "compare-layouts", {**request, "budget": 4}, expected_error="OPERATION_ID_CONFLICT")
        for index in (0, 3):
            trial = compared["trials"][index]
            rejected = self.cli(state, "select-layout", {"operation_id": "cannot-select-" + trial["id"],
                                                         "comparison_id": compared["comparison_id"], "trial_id": trial["id"]},
                                expected_error="TRIAL_NOT_PASSED")
            self.assertEqual(rejected["error"]["status"], trial["status"])
        self.assertEqual(staged_inventory(state), before_inventory)
        self.assertEqual(self.head(state), initial)
        preserved, _ = self.export(state, initial["revision_id"], "comparison-after-probes-export")
        self.assertEqual(preserved["sha256"], first_export["sha256"])

        # Spend the explicitly larger budget under a NEW operation; the earlier
        # comparison and its unexecuted result remain immutable.
        full = self.cli(state, "compare-layouts", {**request, "operation_id": "compare-all", "budget": 4})
        self.assertEqual(full["counts"], {"total": 4, "executed": 4, "passed": 2, "rejected": 2, "unexecuted": 0})
        self.assertEqual(staged_inventory(state), before_inventory)
        chosen = full["trials"][3]
        self.assertEqual((chosen["description_id"], chosen["placement"], chosen["status"]), ("approved", "swap", "passed"))
        select_request = {"operation_id": "select-approved-swap", "comparison_id": full["comparison_id"], "trial_id": chosen["id"]}
        selected = self.cli(state, "select-layout", select_request)
        self.assertEqual(selected["required_action"], "validate")
        self.assertNotIn("validation_id", selected)
        self.assertEqual(selected["comparison_id"], full["comparison_id"])
        self.assertEqual(selected["trial_id"], chosen["id"])
        self.assertEqual(self.cli(state, "select-layout", select_request), selected)
        self.cli(state, "select-layout", {**select_request, "trial_id": full["trials"][2]["id"]},
                 expected_error="OPERATION_ID_CONFLICT")
        after_select = staged_inventory(state)
        self.assertEqual(len(after_select[0]), len(before_inventory[0]) + 1)
        self.assertEqual(after_select[1], before_inventory[1])
        expected = copy.deepcopy(self.example)
        target = next(row for row in expected["products"] if row["sku"] == "SKU-A")
        target.update(description=approved_text, image=workflows.ALTERNATE_IMAGE)
        view = self.cli(state, "inspect", {"candidate_id": selected["candidate_id"]})
        self.assertTrue(pdf_oracle.exact_json(view["data"], expected))
        self.assertEqual(view["slot_assignments"], workflows.SWAPPED_SLOTS)
        self.assertEqual(self.head(state), initial, "selecting a trial silently committed it")

        validation = self.validate(state, "validate-selected", selected)
        self.assertIs(validation["passed"], True, validation)
        commit_request = {"operation_id": "commit-selected", "candidate_id": selected["candidate_id"],
                          "validation_id": validation["validation_id"]}
        self.cli(state, "commit", commit_request, discard_response=True)
        receipt = self.cli(state, "status", {"operation_id": "commit-selected"})["receipt"]
        self.assertEqual(self.cli(state, "commit", commit_request), receipt)
        final = self.head(state)
        self.assertEqual(final["revision"], 1)
        self.assertTrue(pdf_oracle.exact_json(final["data"], expected))
        self.assertEqual(final["slot_assignments"], workflows.SWAPPED_SLOTS)
        self.cli(state, "select-layout", {**select_request, "operation_id": "select-old-comparison"},
                 expected_error="STALE_REVISION")
        self.assertEqual(self.head(state), final)
        _, final_path = self.export(state, final["revision_id"], "comparison-final-export")
        observed = pdf_oracle.assert_pdf_matches(self, final_path, expected, self.layout, self.resources,
                                                 slot_assignments=workflows.SWAPPED_SLOTS,
                                                 slot_origins_mm=workflows.SLOT_ORIGINS_MM)
        pdf_oracle.assert_card_translated(self, initial_pdf, observed, before_origin_mm=(110, 40),
                                         after_origin_mm=(15, 40), sku="SKU-B")
        historical, _ = self.export(state, initial["revision_id"], "comparison-historical-export")
        self.assertEqual(historical["sha256"], first_export["sha256"])


if __name__ == "__main__":
    unittest.main()
