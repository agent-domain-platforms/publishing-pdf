"""Insert one synthetic catalog row and verify its published page movement."""

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import tomllib


PROFILE = "catalog-table-a4@1"
FIELDS = ("id", "name", "price", "spec")
NEW_ROW = {"id": "SKU-000", "name": "New Sample", "price": "001490", "spec": "500 ml"}
MOVED = [{"row_id": "SKU-011", "from_page": 1, "to_page": 2}]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def absolute_path(value):
    path = Path(value)
    if not path.is_absolute():
        raise argparse.ArgumentTypeError("supply an absolute path")
    return path


def edition(rows, moves):
    return {"page_count": (len(rows) + 10) // 11,
            "row_pages": {row["id"]: index // 11 + 1 for index, row in enumerate(rows)},
            "moved_rows": moves}


def check_pdf(data, count):
    # The pinned Typst fixture has a plain page tree and inline A4 MediaBoxes.
    trees = re.findall(rb"(?m)^\d+ 0 obj\r?\n<</Type/Pages/Count (\d+)/Kids\[([^\r\n]*)\]>>\r?\nendobj", data)
    require(data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF") and len(trees) == 1,
            "export is missing the expected Typst PDF structure")
    declared, kids = trees[0]
    refs = re.findall(rb"(\d+) 0 R", kids)
    require(int(declared) == count and len(refs) == len(set(refs)) == count, "PDF page count differs")
    for ref in refs:
        pattern = rb"(?m)^" + ref + rb" 0 obj\r?\n<</Type/Page\b([^\r\n]*)>>\r?\nendobj"
        page = re.search(pattern, data)
        require(page and b"/MediaBox[0 0 595.2756 841.8898]" in page[1], "expected an A4 page object")


def export_bytes(response, out, count):
    path = Path(response["path"]).resolve(strict=True)
    require(path.is_relative_to(out) and path.is_file(), "export escaped the output directory")
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == response["sha256"], "export digest differs from the receipt")
    check_pdf(data, count)
    return path, data


def workflow(package, out, cli):
    version = tomllib.loads((package / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    fixture_path = package / "src/agent_domain_publishing/resources/table-example.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    rows = fixture["rows"]
    require([row["id"] for row in rows] == [f"SKU-{index:03d}" for index in range(1, 12)],
            "expected the bundled eleven-row fixture")
    require(NEW_ROW["id"] not in {row["id"] for row in rows}, "new row ID already exists")

    out.mkdir(exist_ok=False)
    with TemporaryDirectory(prefix="working-", dir=out) as directory:
        scratch = Path(directory).resolve()
        require(scratch.parent == out, "temporary workspace escaped the output directory")
        return compose(cli, out, scratch, version, fixture)


def compose(cli, out, scratch, version, fixture):
    rows = fixture["rows"]
    state = scratch / "catalog"
    env = {name: value for name, value in os.environ.items() if name not in {"PYTHONPATH", "PYTHONHOME"}}
    env.update(TMP=str(scratch), TEMP=str(scratch), TMPDIR=str(scratch),
               PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")

    def call(args, request=None):
        completed = subprocess.run([str(cli), *args], input=json.dumps(request) if request is not None else "",
                                   encoding="utf-8", cwd=out, env=env, timeout=150,
                                   capture_output=True, shell=False)
        name = args[2] if args[0] == "--state" else args[0]
        require(completed.returncode == 0, f"CLI command failed: {name}")
        response = json.loads(completed.stdout)
        require(isinstance(response, dict) and response.get("ok", True) is True, "CLI returned an error")
        return response

    def run(command, operation=None, **fields):
        args = ["--state", str(state), command]
        if operation is None:
            return call(args)
        return call([*args, "--request", "-"], {"operation_id": operation, **fields})

    require(call(["--version"]).get("version") == version, "installed CLI version differs from the package")
    before = run("init", "initial", example=True, profile=PROFILE)
    initial_pages = edition(rows, [])
    require(before["data"] == fixture and before["pagination"] == initial_pages, "initial edition differs from fixture")
    first = run("export", "initial-pdf", revision_id=before["revision_id"])
    original_path, original = export_bytes(first, out, 1)

    ref = before["reference"]
    require(ref["request_field"] == "base_revision_id" and ref["id"] == before["revision_id"],
            "initial revision reference differs")
    candidate = run("insert-row", "insert", **{ref["request_field"]: ref["id"]},
                    before_id="SKU-001", row=NEW_ROW)
    require(run("inspect")["head_revision_id"] == before["revision_id"], "insertion advanced the head")
    new_rows = [NEW_ROW, *rows]
    expected = edition(new_rows, MOVED)
    checked = run("validate", "check", candidate_id=candidate["candidate_id"])
    require(checked["passed"] is True and checked["validation_policy"] == "catalog-table-ink@1"
            and checked["diagnostics"] == [] and checked["pagination"] == expected
            and checked["candidate_id"] == candidate["candidate_id"]
            and checked["candidate_sha256"] == candidate["candidate_sha256"], "candidate validation differs")
    metrics = checked["metrics"]
    text = metrics["pdf"]["text"]
    headers = Counter((item["page"], item["field"]) for item in text
                      if item["row_id"] is None and item["field"].startswith("header_") and item["bounds_pt"])
    require(headers == Counter((page, f"header_{field}") for page in (1, 2) for field in FIELDS),
            "PDF validation did not observe all four headers on both pages")
    cells = Counter((item["row_id"], item["field"], item["page"]) for item in text
                    if item["row_id"] is not None and item["bounds_pt"])
    require(cells == Counter((row_id, field, page) for row_id, page in expected["row_pages"].items()
                             for field in FIELDS), "PDF validation did not observe every complete cell")

    after = run("commit", "commit", candidate_id=candidate["candidate_id"],
                validation_id=checked["validation_id"])
    head = run("inspect")
    require(after["revision"] == 1 and head["head_revision_id"] == after["revision_id"]
            and head["data"] == {**fixture, "rows": new_rows} and head["pagination"] == expected,
            "committed rows, order or page movement differ")
    second = run("export", "updated-pdf", revision_id=after["revision_id"])
    _, updated = export_bytes(second, out, 2)
    require(second["artifact_id"] == after["artifact_id"] == checked["artifact_id"]
            and second["sha256"] == metrics["pdf_sha256"], "export is not the PDF that passed validation")
    require(original_path.read_bytes() == original, "the initial PDF changed")
    (out / "before.pdf").write_bytes(original)
    (out / "after.pdf").write_bytes(updated)
    return {
        "domain": "publishing", "version": version, "ok": True,
        "before": {"rows": 11, "pages": 1, "sku_011_page": 1},
        "after": {"rows": 12, "pages": 2, "sku_011_page": 2},
        "checks": {"one_row_inserted_at_front": True, "original_rows_preserved": True,
                   "sku_011_moved_to_page_two": True, "pdf_page_tree_matches": True,
                   "validated_pdf_repeats_all_four_headers": True, "validated_pdf_has_every_cell": True,
                   "export_matches_validated_pdf": True, "original_pdf_unchanged": True},
        "artifacts": ["before.pdf", "after.pdf"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=absolute_path, required=True)
    parser.add_argument("--out", type=absolute_path, required=True)
    parser.add_argument("--cli", type=absolute_path, required=True)
    args = parser.parse_args()
    try:
        package = args.package.resolve(strict=True)
        cli = args.cli.resolve(strict=True)
        require(package.is_dir() and cli.is_file(), "expected a package directory and an installed CLI file")
        require(not args.out.exists() and not args.out.is_symlink(), "--out already exists")
        out = args.out.resolve()
        require(not out.is_relative_to(package), "--out must be outside the package directory")
        result = workflow(package, out, cli)
    except RuntimeError as error:
        parser.exit(1, f"publishing: {error}\n")
    except (OSError, subprocess.TimeoutExpired):
        parser.exit(1, "publishing: could not complete a required file or CLI operation\n")
    except (ValueError, KeyError, TypeError):
        parser.exit(1, "publishing: package data or a CLI response did not match the expected format\n")
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
