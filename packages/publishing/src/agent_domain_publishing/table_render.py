"""Bounded catalogue-table renderer with source and final-PDF verification.

Eleven 20 mm rows occupy each A4 page; row order alone determines pagination.
No field is truncated, clipped, summarized, or scaled. PDFium tight glyph boxes
are a geometry guard, not a certification of arbitrary PDF painting semantics.
"""
from __future__ import annotations

from ctypes import c_double
from importlib.resources import files
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess

from .render import FONT_SHA256, FONT_URL, INK_ROUNDING_PT, PT, TYPST_VERSION

PROFILE = "catalog-table-a4@1"
VALIDATION_POLICY = "catalog-table-ink@1"
ROWS_PER_PAGE = 11
COLUMN_EDGES_MM = (15, 43, 109, 139, 195)
FIELDS = ("id", "name", "price", "spec")
HEADERS = ("ID", "Name", "Price", "Spec")
ROW_TOP_MM = 38
ROW_HEIGHT_MM = 20
RESOURCE = files("agent_domain_publishing").joinpath("resources", "catalog-table.typ")
NUMBERS = {"width_pt", "height_pt", "max_unbreakable_width_pt", "origin_x_pt", "origin_y_pt", "allowed_width_pt", "allowed_height_pt"}


def _sha(value):
    return hashlib.sha256(value).hexdigest()


def _diagnostic(code, row_id=None, field=None, page=None, observed=None, expected=None):
    return {"code": code, "row_id": row_id, "field": field, "page": page,
            "observed": observed, "expected": expected}


def _finite(value):
    return type(value) in (float, int) and math.isfinite(value)


def _cells(data):
    for index, row in enumerate(data["rows"]):
        page = index // ROWS_PER_PAGE + 1
        y = ROW_TOP_MM + index % ROWS_PER_PAGE * ROW_HEIGHT_MM
        for column, field in enumerate(FIELDS):
            left, right = COLUMN_EDGES_MM[column:column + 2]
            yield row, field, page, [(left + 2) * PT, (y + 2) * PT, (right - 2) * PT, (y + 18) * PT], (left + 2) * PT, (y + 3) * PT


def _measurements(rows, data):
    expected = {(row["id"], field): (page, box, x, y)
                for row, field, page, box, x, y in _cells(data)}
    errors, seen = [], set()
    if not isinstance(rows, list):
        return [_diagnostic("TABLE_MEASUREMENT_UNAVAILABLE", expected="one metric per row and column")]
    for metric in rows:
        if not isinstance(metric, dict) or not isinstance(metric.get("row_id"), str) or not isinstance(metric.get("field"), str):
            errors.append(_diagnostic("TABLE_MEASUREMENT_UNAVAILABLE", observed=metric))
            continue
        key = metric["row_id"], metric["field"]
        if key not in expected or key in seen:
            errors.append(_diagnostic("TABLE_MEASUREMENT_UNAVAILABLE", *key, observed=metric, expected="one recognized row/field"))
            continue
        seen.add(key)
        page, box, x, y = expected[key]
        if (set(metric) != NUMBERS | {"row_id", "field", "page"}
                or any(not _finite(metric.get(name)) or metric[name] < 0 for name in NUMBERS)
                or type(metric.get("page")) is not int or metric["page"] != page):
            errors.append(_diagnostic("TABLE_MEASUREMENT_UNAVAILABLE", *key, page, observed=metric))
            continue
        contract = {"origin_x_pt": x, "origin_y_pt": y, "allowed_width_pt": box[2] - box[0], "allowed_height_pt": 15 * PT}
        if any(abs(metric[name] - value) > INK_ROUNDING_PT for name, value in contract.items()):
            errors.append(_diagnostic("TABLE_MEASUREMENT_UNAVAILABLE", *key, page, observed=metric, expected=contract))
        elif max(metric["width_pt"], metric["max_unbreakable_width_pt"]) > contract["allowed_width_pt"] + INK_ROUNDING_PT or metric["height_pt"] > contract["allowed_height_pt"] + INK_ROUNDING_PT:
            errors.append(_diagnostic("TABLE_TEXT_OVERFLOW", *key, page,
                                      observed={name: metric[name] for name in ("width_pt", "height_pt", "max_unbreakable_width_pt")}, expected=contract))
    for key in sorted(set(expected) - seen):
        errors.append(_diagnostic("TABLE_MEASUREMENT_UNAVAILABLE", *key, expected[key][0], expected="one measurement for this cell"))
    return errors


def _page_text(page):
    """Keep scalar identity and a character-index map; never apply NFKC."""
    from pypdfium2 import raw
    text = page.get_textpage()
    stream, glyphs = [], []
    try:
        for index in range(text.count_chars()):
            codepoint = raw.FPDFText_GetUnicode(text, index)
            if not 0 < codepoint <= 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF or raw.FPDFText_HasUnicodeMapError(text, index) != 0:
                raise RuntimeError("PDF character has no reliable Unicode mapping")
            char = chr(codepoint)
            generated = raw.FPDFText_IsGenerated(text, index)
            if generated not in (0, 1) or generated and not char.isspace():
                raise RuntimeError("PDF contains an unobservable generated character")
            if char == "\r":
                # PDFium generates CR/LF pairs. The LF retains its index.
                if not generated:
                    raise RuntimeError("Unexpected literal CR in PDF")
                continue
            if char == "\n":
                stream.append(char)
                glyphs.append(None)
                continue
            left, bottom, right, top = text.get_charbox(index, loose=False)
            x, y = c_double(), c_double()
            if not raw.FPDFText_GetCharOrigin(text, index, x, y):
                raise RuntimeError("PDF character origin unavailable")
            box = (left, page.get_height() - top, right, page.get_height() - bottom)
            if not all(math.isfinite(value) for value in (*box, x.value, y.value)) or right < left or top < bottom:
                raise RuntimeError("PDF character bounds unavailable")
            stream.append(char)
            glyphs.append((x.value, page.get_height() - y.value, box))
    finally:
        text.close()
    return "".join(stream), glyphs


def _source_pattern(source):
    # One wrap break may represent exactly one source space, not an arbitrary
    # whitespace run. Repeated internal spaces therefore cannot collapse unseen.
    parts = []
    index = 0
    while index < len(source):
        char = source[index]
        if index and not char.isspace() and not source[index - 1].isspace():
            parts.append("\n?")  # CJK/other wrap without a source separator.
        if char == " ":
            stop = index + 1
            while stop < len(source) and source[stop] == " ":
                stop += 1
            count = stop - index
            # A single wrap-space can be retained before a generated newline.
            # For runs, require every original space; a newline is not evidence
            # that an additional source space survived shaping/extraction.
            parts.append("(?: \n?|\n)" if count == 1 else " " * count + "\n?")
            index = stop
            continue
        parts.append(re.escape(char))
        index += 1
    return "".join(parts)


def _inspect_pdf(pdf, data):
    import pypdfium2 as pdfium
    errors, evidence, observed_pages = [], [], {}
    page_count = (len(data["rows"]) + ROWS_PER_PAGE - 1) // ROWS_PER_PAGE
    cell_specs = list(_cells(data))
    with pdfium.PdfDocument(pdf) as document:
        if len(document) != page_count:
            return [_diagnostic("TABLE_PAGE_CONTRACT", observed=len(document), expected=page_count)], evidence, None
        for page_index in range(page_count):
            page = document[page_index]
            try:
                if (page.get_rotation() != 0 or any(abs(a - b) > INK_ROUNDING_PT for a, b in zip(page.get_bbox(), (0, 0, 210 * PT, 297 * PT)))):
                    errors.append(_diagnostic("TABLE_PAGE_CONTRACT", page=page_index + 1, observed=list(page.get_bbox()), expected="unrotated origin-zero A4"))
                    continue
                stream, glyphs = _page_text(page)
                expected = [(None, "title", "CATALOG TABLE", [15 * PT, 12 * PT, 195 * PT, 24 * PT], 15 * PT)]
                expected.extend((None, "header_" + field, label, [(COLUMN_EDGES_MM[i] + 2) * PT, 30 * PT, (COLUMN_EDGES_MM[i + 1] - 2) * PT, 36 * PT], (COLUMN_EDGES_MM[i] + 2) * PT)
                                for i, (field, label) in enumerate(zip(FIELDS, HEADERS)))
                expected.extend((row["id"], field, row[field], box, x) for row, field, number, box, x, _ in cell_specs if number == page_index + 1)
                expected.append((None, "footer", f"Page {page_index + 1} / {page_count}", [15 * PT, 278 * PT, 195 * PT, 287 * PT], 15 * PT))
                covered = set()
                for row_id, field, source, allowed, origin_x in expected:
                    # Empty values have no glyph span; page coverage below still
                    # rejects any unexpected painted characters in an empty cell.
                    if not source:
                        evidence.append({"row_id": row_id, "field": field, "page": page_index + 1, "bounds_pt": None, "allowed_bounds_pt": allowed, "empty": True})
                        continue
                    matches = []
                    pattern = re.compile(_source_pattern(source))
                    start = 0
                    while (match := pattern.search(stream, start)) is not None:
                        start = match.start() + 1
                        visible = [(i, glyphs[i]) for i in range(match.start(), match.end()) if glyphs[i] is not None and not stream[i].isspace()]
                        if not visible:
                            continue
                        first = next((glyphs[i] for i in range(match.start(), match.end()) if glyphs[i] is not None), None)
                        if first is not None and abs(first[0] - origin_x) <= .1 and allowed[1] <= first[1] <= allowed[3]:
                            matches.append((match, visible))
                    if len(matches) != 1:
                        errors.append(_diagnostic("TABLE_TEXT_UNOBSERVABLE", row_id, field, page_index + 1, len(matches), "one complete literal source span in its cell"))
                        continue
                    match, visible = matches[0]
                    covered.update(i for i, _ in visible)
                    boxes = [item[2] for _, item in visible]
                    bounds = [min(box[0] for box in boxes), min(box[1] for box in boxes), max(box[2] for box in boxes), max(box[3] for box in boxes)]
                    evidence.append({"row_id": row_id, "field": field, "page": page_index + 1, "bounds_pt": bounds, "allowed_bounds_pt": allowed})
                    if (bounds[0] < allowed[0] - INK_ROUNDING_PT or bounds[1] < allowed[1] - INK_ROUNDING_PT
                            or bounds[2] > allowed[2] + INK_ROUNDING_PT or bounds[3] > allowed[3] + INK_ROUNDING_PT):
                        errors.append(_diagnostic("TABLE_TEXT_OVERFLOW", row_id, field, page_index + 1, bounds, allowed))
                    elif field == "id" and row_id is not None:
                        observed_pages[row_id] = page_index + 1
                extra = [i for i, char in enumerate(stream) if not char.isspace() and i not in covered]
                if extra:
                    errors.append(_diagnostic("TABLE_TEXT_UNOBSERVABLE", page=page_index + 1,
                                              observed={"unmatched_characters": len(extra)}, expected="all painted text accounted for by source, header, title, and footer"))
            finally:
                page.close()
    pagination = {"page_count": page_count, "row_pages": observed_pages} if not errors and len(observed_pages) == len(data["rows"]) else None
    return errors, evidence, pagination


def render_table(data: dict, work: Path):
    """Return PDF/diagnostics/evidence; pagination exists only after full success.

    Input follows the caller's validated v1 table schema. Work must be new or
    empty. ADP_TYPST and ADP_FONT_DIR obey the fixed-card pinned runtime contract.
    Layout wrap breaks are observed without compatibility normalization; source
    whitespace that PDF extraction cannot account for is rejected, not repaired.
    """
    metrics = {"profile": PROFILE, "validation_policy": VALIDATION_POLICY, "runtime": {}, "measurements": [], "pdf": {}}
    errors = []
    try:
        if (not isinstance(data, dict) or not isinstance(data.get("rows"), list) or not 1 <= len(data["rows"]) <= 100
                or any(not isinstance(row, dict) or set(row) != set(FIELDS) or any(not isinstance(row[field], str) for field in FIELDS) for row in data["rows"])
                or len({row["id"] for row in data["rows"]}) != len(data["rows"])):
            return None, [_diagnostic("TABLE_INPUT_SCHEMA", expected="1..100 uniquely identified rows with id/name/price/spec strings")], metrics
        work = Path(work)
        if work.is_symlink() or work.exists() and (not work.is_dir() or any(work.iterdir())):
            return None, [_diagnostic("WORKSPACE_NOT_EMPTY", observed=str(work))], metrics
        executable = os.environ.get("ADP_TYPST") or shutil.which("typst")
        if not executable:
            return None, [_diagnostic("TYPST_UNAVAILABLE", expected=TYPST_VERSION)], metrics
        font_directory = os.environ.get("ADP_FONT_DIR")
        if not font_directory or not Path(font_directory).is_dir():
            return None, [_diagnostic("FONT_CONTRACT", expected="dedicated ADP_FONT_DIR with pinned Noto Sans KR")], metrics
        fonts = [path for path in Path(font_directory).rglob("*") if path.is_file() and path.suffix.lower() in {".ttf", ".otf", ".ttc", ".otc"}]
        if len(fonts) != 1 or _sha(fonts[0].read_bytes()) != FONT_SHA256:
            return None, [_diagnostic("FONT_CONTRACT", expected={"sha256": FONT_SHA256, "url": FONT_URL})], metrics
        version = subprocess.run([str(executable), "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        if version.returncode or not re.match(r"^typst 0\.15\.1(?:\s|$)", version.stdout):
            return None, [_diagnostic("TYPST_VERSION", observed=version.stdout.strip(), expected=TYPST_VERSION)], metrics
        import pypdfium2 as pdfium
        template = RESOURCE.read_bytes()
        metrics["runtime"] = {"typst_version": version.stdout.strip(), "typst_executable_sha256": _sha(Path(shutil.which(str(executable)) or executable).read_bytes()),
                              "font_sha256": FONT_SHA256, "template_sha256": _sha(template), "pdfium_version": str(pdfium.PDFIUM_INFO), "pypdfium2_version": str(pdfium.PYPDFIUM_INFO)}
        work.mkdir(parents=True, exist_ok=True)
        work = work.resolve()
        (work / "catalog-table.typ").write_bytes(template)
        (work / "data.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        common = ["--root", str(work), "--font-path", str(Path(font_directory).resolve()), "--ignore-system-fonts", "--ignore-embedded-fonts", "--creation-timestamp", "0", "--input", "data=/data.json"]
        commands = [("compile", [str(executable), "compile", str(work / "catalog-table.typ"), str(work / "artifact.pdf"), *common]),
                    ("measure", [str(executable), "eval", "--in", str(work / "catalog-table.typ"), "query(metadata).map(x => x.value)", *common])]
        for name, command in commands:
            run = subprocess.run(command, cwd=work, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            (work / (name + ".json")).write_text(json.dumps({"exit_code": run.returncode, "stderr": run.stderr, "stdout": run.stdout}, ensure_ascii=False), encoding="utf-8")
            if run.returncode:
                return None, [_diagnostic("COMPILE_ERROR" if name == "compile" else "TABLE_MEASUREMENT_UNAVAILABLE", observed=run.stderr)], metrics
            if run.stderr.strip():
                errors.append(_diagnostic("TYPST_WARNING", observed=run.stderr, expected="warning-free pinned rendering"))
            if name == "measure":
                metrics["measurements"] = json.loads(run.stdout)
        errors.extend(_measurements(metrics["measurements"], data))
        pdf = (work / "artifact.pdf").read_bytes()
        pdf_errors, evidence, pagination = _inspect_pdf(pdf, data)
        errors.extend(pdf_errors)
        metrics["pdf"] = {"text": evidence}
        metrics["pdf_sha256"] = _sha(pdf)
        if not errors and pagination is not None:
            metrics["pagination"] = pagination
        (work / "evidence.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
        return pdf, errors, metrics
    except subprocess.TimeoutExpired:
        return None, [_diagnostic("RENDER_TIMEOUT", expected="version within 10s; compile/measurement within 60s each")], metrics
    except ImportError as error:
        return None, [_diagnostic("DEPENDENCY_MISSING", observed=str(error))], metrics
    except RuntimeError as error:
        return None, [_diagnostic("TABLE_PDF_INSPECTION_ERROR", observed=str(error))], metrics
    except (OSError, ValueError, TypeError, KeyError) as error:
        return None, [_diagnostic("RENDER_ERROR", observed=str(error))], metrics
