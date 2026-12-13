"""Run either alpha 5 workflow against the installed JSON CLI."""

import argparse
import json
from pathlib import Path
import subprocess


def invoke(cli, state, command, operation, **fields):
    request = {"operation_id": operation, **fields}
    completed = subprocess.run(
        [cli, "--state", str(state), command, "--request", "-"],
        input=json.dumps(request), encoding="utf-8", capture_output=True, check=True,
    )
    return json.loads(completed.stdout)


def base(receipt):
    ref = receipt["reference"]
    return {ref["request_field"]: ref["id"]}


def publish(run, candidate):
    candidate_id = candidate["candidate_id"]
    checked = run("validate", "check", candidate_id=candidate_id)
    if not checked["passed"]:
        raise RuntimeError(json.dumps(checked["diagnostics"], ensure_ascii=False))
    committed = run("commit", "commit", candidate_id=candidate_id, validation_id=checked["validation_id"])
    output = run("export", "export", revision_id=committed["revision_id"])
    return checked, output


def table(run):
    initial = run("init", "init", profile="catalog-table-a4@1", example=True)
    inserted = run("insert-row", "insert", **base(initial), before_id="SKU-001",
                   row={"id": "SKU-000", "name": "New Sample", "price": "001490", "spec": "500 ml"})
    changed = run("edit-row", "edit", **base(inserted), row_id="SKU-002", changes={"spec": "520 ml"})
    checked, output = publish(run, changed)
    pages = checked["pagination"]
    if pages["page_count"] != 2 or pages["moved_rows"] != [
        {"row_id": "SKU-011", "from_page": 1, "to_page": 2},
    ]:
        raise RuntimeError(f"Unexpected pagination: {pages}")
    return {"initial_pages": initial["pagination"]["page_count"], "pagination": pages, "output": output}


def compare(run):
    initial = run("init", "init", example=True)
    report = run("compare-layouts", "compare", **base(initial), sku="SKU-A",
                 descriptions=[{"id": "preferred", "text": "W" * 100},
                               {"id": "fallback", "text": "An approved replacement."}],
                 placements=["keep", "swap"], budget=3)
    if [trial["status"] for trial in report["trials"]] != ["rejected", "rejected", "passed", "unexecuted"]:
        raise RuntimeError(f"Unexpected comparison: {report['trials']}")
    chosen = next(trial for trial in report["trials"] if trial["status"] == "passed")
    candidate = run("select-layout", "select", comparison_id=report["comparison_id"], trial_id=chosen["id"])
    _, output = publish(run, candidate)
    return {"comparison_id": report["comparison_id"], "trials": report["trials"],
            "selected_trial": chosen["id"], "output": output}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workflow", choices=["table", "compare"])
    parser.add_argument("--state-root", type=Path, default=Path("publishing-demo"))
    parser.add_argument("--cli", default="adp-publishing")
    args = parser.parse_args()
    state = args.state_root / args.workflow

    def run(command, operation, **fields):
        return invoke(args.cli, state, command, operation, **fields)

    workflow = table if args.workflow == "table" else compare
    print(json.dumps(workflow(run), indent=2))


if __name__ == "__main__":
    main()
