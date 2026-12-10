"""Pinned fixed-card renderer; a PDF is a candidate until diagnostics are empty.

The store owns asset approval and revision/operation semantics. This module owns
the bounded input profile, image decoding, isolated Typst execution, measured
layout, and inspection of the actual PDF's glyphs and image pixels.
"""
from __future__ import annotations

from ctypes import c_double
import hashlib
from importlib.resources import files
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import unicodedata

TYPST_VERSION = "0.15.1"
VALIDATION_POLICY = "fixed-card-ink@1"
FONT_SHA256 = "194018e6b2b293a7964f037b25c0249ce1418bc9ab3c971060a03aa57861e252"
FONT_URL = "https://raw.githubusercontent.com/google/fonts/b38c5c93af322c45f633e17ac440ec1e6c94d489/ofl/notosanskr/NotoSansKR%5Bwght%5D.ttf"
PT = 72 / 25.4
# PDFium supplies single-precision box coordinates. Allow for numeric rounding only.
INK_ROUNDING_PT = .005
TEXT_FIELDS = ("name", "sku", "description", "price", "spec")
PRODUCT_FIELDS = set(TEXT_FIELDS) | {"image"}
METRIC_NUMBERS = {"width_pt", "height_pt", "max_unbreakable_width_pt", "allowed_width_pt", "allowed_height_pt", "origin_x_pt", "origin_y_pt"}
RESOURCE = files("agent_domain_publishing").joinpath("resources")


def _json_resource(name):
    return json.loads(RESOURCE.joinpath(name).read_text(encoding="utf-8"))


def _sha(value):
    return hashlib.sha256(value).hexdigest()


def _issue(code, sku=None, field=None, observed=None, expected=None, *, slot_id=None):
    issue = {"code": code, "sku": sku, "field": field, "observed": observed, "expected": expected}
    if slot_id is not None:
        issue["slot_id"] = slot_id
    return issue


def _resolve_slots(slot_assignments, layout):
    """Resolve a complete bijection without changing the fixed coordinate contract."""
    defaults = {placement["id"]: placement["sku"] for placement in layout["placements"]}
    assignments = defaults if slot_assignments is None else slot_assignments
    if (not isinstance(assignments, dict) or set(assignments) != set(defaults)
            or any(not isinstance(sku, str) for sku in assignments.values())
            or set(assignments.values()) != set(defaults.values())):
        return None, None, [_issue("SLOT_ASSIGNMENT", field="slot_assignments", observed=assignments,
                                  expected={"slots": list(defaults), "skus": list(defaults.values()), "rule": "complete one-to-one mapping"})]
    assignments = {slot: assignments[slot] for slot in defaults}
    effective = {**layout, "placements": [{**placement, "sku": assignments[placement["id"]]}
                                         for placement in layout["placements"]]}
    return assignments, effective, []


def load_example():
    """Return fresh data, PNG bytes by asset ID, and per-SKU approved SHA256 maps."""
    data = _json_resource("example.json")
    contract = _json_resource("asset_contract.json")
    approved = contract["approved_assets"]
    names = {name for choices in approved.values() for name in choices}
    assets = {name: RESOURCE.joinpath("assets", name).read_bytes() for name in sorted(names)}
    return data, assets, approved


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        return False
    try:
        return math.isfinite(value)
    except (OverflowError, ValueError):
        return False


def _validate_input(data, assets):
    errors, image_info = [], {}
    if not isinstance(data, dict) or set(data) - {"schema_version", "products"} or not isinstance(data.get("products"), list):
        return [_issue("INPUT_SCHEMA", expected="object with products array and optional schema_version=1")], image_info
    if "schema_version" in data and (type(data["schema_version"]) is not int or data["schema_version"] != 1):
        errors.append(_issue("INPUT_SCHEMA", field="schema_version", observed=data["schema_version"], expected=1))
    products = data["products"]
    if len(products) != 2 or any(not isinstance(p, dict) for p in products):
        return [_issue("PLACEMENT_MISMATCH", expected="exactly two product objects: SKU-A, SKU-B")], image_info
    if [p.get("sku") for p in products] != ["SKU-A", "SKU-B"]:
        errors.append(_issue("PLACEMENT_MISMATCH", observed=[p.get("sku") for p in products], expected=["SKU-A", "SKU-B"]))
    for product in products:
        sku = product.get("sku")
        if set(product) != PRODUCT_FIELDS:
            errors.append(_issue("INPUT_SCHEMA", sku, observed=sorted(map(str, product)), expected=sorted(PRODUCT_FIELDS)))
        for field in PRODUCT_FIELDS:
            value = product.get(field)
            if not isinstance(value, str) or not value.strip():
                errors.append(_issue("REQUIRED_FIELD_MISSING", sku, field, value, "nonempty string"))
                continue
            if len(value) > 10000:
                errors.append(_issue("TEXT_LIMIT", sku, field, len(value), "at most 10000 Unicode code points"))
            controls = [f"U+{ord(ch):04X}" for ch in value if ch != "\n" and unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"}]
            if controls:
                errors.append(_issue("UNSUPPORTED_TEXT_CONTROL", sku, field, sorted(set(controls)), "literal text; LF is the only supported control"))
        price = product.get("price")
        if not isinstance(price, str) or not re.fullmatch(r"[0-9]+", price):
            errors.append(_issue("PRICE_FORMAT", sku, "price", price, "unsigned ASCII integer KRW string"))
    if not isinstance(assets, dict) or not 1 <= len(assets) <= 16:
        errors.append(_issue("ASSET_SCHEMA", expected="1..16 asset-ID-to-PNG-bytes entries"))
        return errors, image_info
    from PIL import Image
    for name, raw in assets.items():
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,59}\.png", name) or name[:-4].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)), *(f"LPT{i}" for i in range(10))}:
            errors.append(_issue("ASSET_ID", field="image", observed=name, expected="safe lowercase PNG filename without a path"))
            continue
        if not isinstance(raw, bytes) or len(raw) > 8 * 1024 * 1024:
            errors.append(_issue("ASSET_BYTES", field="image", observed=name, expected="PNG bytes, at most 8 MiB"))
            continue
        try:
            with Image.open(io.BytesIO(raw)) as image:
                if image.format != "PNG" or image.mode != "RGB" or image.size != (700, 300) or getattr(image, "n_frames", 1) != 1:
                    errors.append(_issue("IMAGE_PROFILE", field="image", observed={"asset": name, "format": image.format, "mode": image.mode, "size": list(image.size)}, expected="single-frame 700x300 RGB PNG"))
                    continue
                image.load()
                image_info[name] = {"sha256": _sha(raw), "rgb_sha256": _sha(image.tobytes()), "width": 700, "height": 300}
        except Exception as error:
            errors.append(_issue("IMAGE_DECODE", field="image", observed={"asset": name, "error": str(error)}, expected="decodable RGB PNG"))
    for product in products:
        asset = product.get("image")
        if not isinstance(asset, str) or asset not in image_info:
            errors.append(_issue("IMAGE_MISSING", product.get("sku"), "image", asset, "valid supplied image asset"))
    return errors, image_info


def _validate_metrics(rows, layout):
    if not isinstance(rows, list):
        return [_issue("MEASUREMENT_UNAVAILABLE", expected="ten field measurement rows")]
    expected = {(p["sku"], field): (p, region) for p in layout["placements"] for field, region in layout["text_regions"].items()}
    errors, seen = [], set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("sku"), str) or not isinstance(row.get("field"), str) or not isinstance(row.get("slot_id"), str):
            errors.append(_issue("MEASUREMENT_UNAVAILABLE", observed=row, expected="recognized field measurement object"))
            continue
        key = row["sku"], row["field"]
        if key not in expected or key in seen:
            errors.append(_issue("MEASUREMENT_UNAVAILABLE", *key, expected="unique recognized SKU/field", slot_id=row["slot_id"]))
            continue
        seen.add(key)
        placement, region = expected[key]
        slot_id = placement["id"]
        if row["slot_id"] != slot_id:
            errors.append(_issue("MEASUREMENT_UNAVAILABLE", *key, observed=row["slot_id"], expected=slot_id, slot_id=slot_id))
            continue
        if set(row) != METRIC_NUMBERS | {"sku", "field", "slot_id"} or any(not _finite(row.get(k)) or row[k] < 0 for k in METRIC_NUMBERS):
            errors.append(_issue("MEASUREMENT_UNAVAILABLE", *key, expected="complete finite nonnegative numeric metrics", slot_id=slot_id))
            continue
        bounds = {"allowed_width_pt": region["width_mm"] * PT, "allowed_height_pt": region["height_mm"] * PT,
                  "origin_x_pt": (placement["x_mm"] + region["x_mm"]) * PT,
                  "origin_y_pt": (placement["y_mm"] + region["y_mm"]) * PT}
        if any(abs(row[k] - v) > .1 for k, v in bounds.items()):
            errors.append(_issue("MEASUREMENT_UNAVAILABLE", *key, observed={k: row[k] for k in bounds}, expected=bounds, slot_id=slot_id))
            continue
        width = max(row["width_pt"], row["max_unbreakable_width_pt"])
        if width > bounds["allowed_width_pt"] + .1 or row["height_pt"] > bounds["allowed_height_pt"] + .1:
            errors.append(_issue("DESCRIPTION_OVERFLOW" if key[1] == "description" else "TEXT_OVERFLOW", *key,
                                 observed={"width_pt": width, "height_pt": row["height_pt"]},
                                 expected={"width_pt": bounds["allowed_width_pt"], "height_pt": bounds["allowed_height_pt"]}, slot_id=slot_id))
    for key in sorted(set(expected) - seen):
        errors.append(_issue("MEASUREMENT_UNAVAILABLE", *key, expected="one measurement for this SKU/field", slot_id=expected[key][0]["id"]))
    return errors


def _compact(value):
    return "".join(ch for ch in unicodedata.normalize("NFKC", value) if not ch.isspace())


def _pdf_outline_text(pdf):
    """Map normalized text to conservative PDF glyph boxes in page-top coordinates."""
    import pypdfium2 as pdfium
    from pypdfium2 import raw

    chars, glyphs = [], []
    with pdfium.PdfDocument(pdf) as document:
        page = document[0]
        text = page.get_textpage()
        try:
            page_left, page_bottom, _, page_top = page.get_bbox()
            if page.get_rotation() or page_left != 0 or page_bottom != 0:
                raise RuntimeError("PDF glyph bounds require the fixed unrotated page origin")
            for index in range(text.count_chars()):
                codepoint = raw.FPDFText_GetUnicode(text, index)
                if not 0 < codepoint <= 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
                    raise RuntimeError("PDF glyph Unicode mapping unavailable")
                value = _compact(chr(codepoint))
                if not value:
                    continue
                if raw.FPDFText_IsGenerated(text, index) != 0:
                    raise RuntimeError("PDF glyph mapping contains generated non-whitespace")
                left, bottom, right, top = text.get_charbox(index, loose=False)
                x, y = c_double(), c_double()
                if not raw.FPDFText_GetCharOrigin(text, index, x, y):
                    raise RuntimeError("PDF glyph origin unavailable")
                box = (left, page_top - top, right, page_top - bottom)
                if not all(math.isfinite(value) for value in (*box, x.value, y.value)):
                    raise RuntimeError("PDF glyph coordinates are not finite")
                chars.append(value)
                glyphs.extend([(x.value, page_top - y.value, box)] * len(value))
        finally:
            text.close()
            page.close()
    return "".join(chars), glyphs


def _inspect_pdf(pdf, data, image_info, layout):
    import pdfplumber
    from pypdf import PdfReader
    errors, evidence = [], {"text": [], "images": []}
    placements = {p["sku"]: p for p in layout["placements"]}
    with pdfplumber.open(io.BytesIO(pdf)) as document:
        if len(document.pages) != 1:
            return [_issue("PDF_PAGE_CONTRACT", observed=len(document.pages), expected=1)], evidence
        page = document.pages[0]
        if abs(page.width - 210 * PT) > .1 or abs(page.height - 297 * PT) > .1:
            errors.append(_issue("PDF_PAGE_CONTRACT", observed=[page.width, page.height], expected=[210 * PT, 297 * PT]))
        stream, glyphs = _pdf_outline_text(pdf)
        for product in data["products"]:
            sku = product["sku"]
            placement = placements[sku]
            slot_id, ox, oy = placement["id"], placement["x_mm"], placement["y_mm"]
            for field, region in layout["text_regions"].items():
                allowed = [(ox + region["x_mm"]) * PT, (oy + region["y_mm"]) * PT,
                           (ox + region["x_mm"] + region["width_mm"]) * PT,
                           (oy + region["y_mm"] + region["height_mm"]) * PT]
                wanted = _compact(region["prefix"] + product[field])
                found, start = [], 0
                while wanted and (position := stream.find(wanted, start)) >= 0:
                    x, baseline, _ = glyphs[position]
                    if (allowed[0] - INK_ROUNDING_PT <= x <= allowed[2] + INK_ROUNDING_PT
                            and allowed[1] <= baseline <= allowed[3]):
                        found.append(glyphs[position:position + len(wanted)])
                    start = position + 1
                if len(found) != 1:
                    errors.append(_issue("PDF_TEXT_UNOBSERVABLE", sku, field, len(found), "one complete source-matched glyph span anchored in its field", slot_id=slot_id))
                    continue
                boxes = [glyph[2] for glyph in found[0]]
                box = [min(b[0] for b in boxes), min(b[1] for b in boxes),
                       max(b[2] for b in boxes), max(b[3] for b in boxes)]
                evidence["text"].append({"slot_id": slot_id, "sku": sku, "field": field, "bounds_pt": box, "allowed_bounds_pt": allowed})
                if (box[0] < allowed[0] - INK_ROUNDING_PT or box[1] < allowed[1] - INK_ROUNDING_PT
                        or box[2] > allowed[2] + INK_ROUNDING_PT or box[3] > allowed[3] + INK_ROUNDING_PT):
                    errors.append(_issue("DESCRIPTION_OVERFLOW" if field == "description" else "TEXT_OVERFLOW", sku, field, box, allowed, slot_id=slot_id))
        decoded = {Path(image.name).stem: image.image.convert("RGB") for image in PdfReader(io.BytesIO(pdf)).pages[0].images}
        if len(page.images) != 2:
            errors.append(_issue("PDF_IMAGE_COUNT", observed=len(page.images), expected=2))
        for product in data["products"]:
            sku = product["sku"]
            placement = placements[sku]
            slot_id, ox, oy = placement["id"], placement["x_mm"], placement["y_mm"]
            region = layout["image_region"]
            expected = [(ox + region["x_mm"]) * PT, (oy + region["y_mm"]) * PT,
                        (ox + region["x_mm"] + region["width_mm"]) * PT,
                        (oy + region["y_mm"] + region["height_mm"]) * PT]
            placed = [item for item in page.images if all(abs(v - e) < .25 for v, e in zip([item["x0"], item["top"], item["x1"], item["bottom"]], expected))]
            if len(placed) != 1 or placed[0]["name"] not in decoded:
                errors.append(_issue("PDF_IMAGE_UNOBSERVABLE", sku, "image", len(placed), "one decoded source image in its assigned fixed frame", slot_id=slot_id))
                continue
            image = decoded[placed[0]["name"]]
            actual = {"rgb_sha256": _sha(image.tobytes()), "width": image.width, "height": image.height}
            wanted = {key: image_info[product["image"]][key] for key in actual}
            evidence["images"].append({"slot_id": slot_id, "sku": sku, "asset": product["image"], "actual": actual, "expected": wanted,
                                       "bounds_pt": [placed[0]["x0"], placed[0]["top"], placed[0]["x1"], placed[0]["bottom"]], "allowed_bounds_pt": expected})
            if actual != wanted:
                errors.append(_issue("PDF_IMAGE_MISMATCH", sku, "image", actual, wanted, slot_id=slot_id))
    return errors, evidence


def render(data: dict, assets: dict[str, bytes], work: Path, *, slot_assignments=None):
    """Return (candidate PDF bytes or None, diagnostics, evidence dictionary).

    Nonempty diagnostics always mean rejection. Compiled invalid candidates are
    returned for review only. Work must be a new path or an existing empty folder.
    ADP_TYPST selects an executable (not a shell command); otherwise PATH is used.
    ADP_FONT_DIR must contain only the pinned Noto Sans KR font, recursively.
    slot_assignments is a complete card-A/card-B to SKU-A/SKU-B bijection; None
    uses the original assignment. The source data and assets are never mutated.
    """
    metrics = {"profile": "fixed-card-a4@2", "runtime": {}, "measurements": [], "pdf": {}}
    try:
        errors, image_info = _validate_input(data, assets)
    except ImportError as error:
        return None, [_issue("DEPENDENCY_MISSING", observed=str(error), expected="Pillow, pdfplumber, pypdf and pypdfium2 installed")], metrics
    if errors:
        return None, errors, metrics
    layout = _json_resource("layout_contract.json")
    assignments, layout, errors = _resolve_slots(slot_assignments, layout)
    if errors:
        return None, errors, metrics
    metrics["slot_assignments"] = assignments
    metrics["slot_assignments_sha256"] = _sha(json.dumps(assignments, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    try:
        work = Path(work)
        if work.is_symlink() or (work.exists() and (not work.is_dir() or any(work.iterdir()))):
            return None, [_issue("WORKSPACE_NOT_EMPTY", observed=str(work), expected="new or empty isolated directory")], metrics
    except (OSError, TypeError, ValueError) as error:
        return None, [_issue("WORKSPACE_UNAVAILABLE", observed=str(error))], metrics
    executable = os.environ.get("ADP_TYPST") or shutil.which("typst")
    if not executable:
        return None, [_issue("TYPST_UNAVAILABLE", expected="Typst 0.15.1 on PATH or ADP_TYPST executable path")], metrics
    font_directory = os.environ.get("ADP_FONT_DIR")
    if not font_directory or not Path(font_directory).is_dir():
        return None, [_issue("FONT_CONTRACT", expected="ADP_FONT_DIR containing the pinned NotoSansKR.ttf")], metrics
    try:
        font_files = [p for p in Path(font_directory).rglob("*") if p.is_file() and p.suffix.lower() in {".ttf", ".otf", ".ttc", ".otc"}]
        if len(font_files) != 1 or _sha(font_files[0].read_bytes()) != FONT_SHA256:
            return None, [_issue("FONT_CONTRACT", observed=[p.name for p in font_files], expected={"only_font_sha256": FONT_SHA256, "url": FONT_URL})], metrics
    except OSError as error:
        return None, [_issue("FONT_CONTRACT", observed=str(error), expected="readable pinned font directory")], metrics
    try:
        version = subprocess.run([str(executable), "--version"], capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace")
        if version.returncode or not re.match(r"^typst 0\.15\.1(?:\s|$)", version.stdout):
            return None, [_issue("TYPST_VERSION", observed=version.stdout.strip(), expected=TYPST_VERSION)], metrics
        executable_path = Path(shutil.which(str(executable)) or executable).resolve()
        metrics["runtime"] = {"typst_version": version.stdout.strip(), "typst_executable_sha256": _sha(executable_path.read_bytes()), "font_sha256": FONT_SHA256,
                              "template_sha256": _sha(RESOURCE.joinpath("card.typ").read_bytes()),
                              "layout_sha256": _sha(RESOURCE.joinpath("layout_contract.json").read_bytes())}
        work.mkdir(parents=True, exist_ok=True)
        work = work.resolve()
        (work / "assets").mkdir()
        (work / "card.typ").write_bytes(RESOURCE.joinpath("card.typ").read_bytes())
        (work / "data.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        render_data = {**data, "slots": layout["placements"]}
        (work / "render.json").write_text(json.dumps(render_data, ensure_ascii=False), encoding="utf-8")
        for name, raw in assets.items():
            (work / "assets" / name).write_bytes(raw)
        common = ["--root", str(work), "--font-path", str(Path(font_directory).resolve()), "--ignore-system-fonts", "--ignore-embedded-fonts", "--creation-timestamp", "0", "--input", "data=/render.json", "--input", "assets=/assets"]
        commands = [("compile", [str(executable), "compile", str(work / "card.typ"), str(work / "artifact.pdf"), *common]),
                    ("measure", [str(executable), "eval", "--in", str(work / "card.typ"), "query(metadata).map(x => x.value)", *common])]
        logs = {}
        for name, command in commands:
            run = subprocess.run(command, cwd=work, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            logs[name] = {"exit_code": run.returncode, "stderr": run.stderr, "stdout": run.stdout}
            (work / (name + ".json")).write_text(json.dumps(logs[name], ensure_ascii=False), encoding="utf-8")
            if run.returncode:
                return None, [_issue("COMPILE_ERROR" if name == "compile" else "MEASUREMENT_UNAVAILABLE", observed=run.stderr)], metrics
            if run.stderr.strip():
                errors.append(_issue("TYPST_WARNING", observed=run.stderr, expected="warning-free pinned-font rendering"))
        rows = json.loads(logs["measure"]["stdout"])
        metrics["measurements"] = rows
        errors.extend(_validate_metrics(rows, layout))
        pdf = (work / "artifact.pdf").read_bytes()
        from pypdf.errors import PyPdfError
        from pdfminer.psparser import PSException
        from pypdfium2 import PDFIUM_INFO, PYPDFIUM_INFO
        metrics["runtime"].update(pdfium_version=str(PDFIUM_INFO), pypdfium2_version=str(PYPDFIUM_INFO))
        try:
            pdf_errors, evidence = _inspect_pdf(pdf, data, image_info, layout)
        except (PyPdfError, PSException, RuntimeError) as error:
            return pdf, errors + [_issue("PDF_INSPECTION_ERROR", observed=str(error), expected="readable PDF with complete observable text and images")], metrics
        errors.extend(pdf_errors)
        metrics["pdf"] = evidence
        metrics["pdf_sha256"] = _sha(pdf)
        metrics["assets"] = image_info
        (work / "evidence.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
        return pdf, errors, metrics
    except subprocess.TimeoutExpired:
        return None, [_issue("RENDER_TIMEOUT", expected="version within 10s; compile and measurement each within 60s")], metrics
    except ImportError as error:
        return None, [_issue("DEPENDENCY_MISSING", observed=str(error), expected="Pillow, pdfplumber, pypdf and pypdfium2 installed")], metrics
    except (OSError, ValueError, KeyError, TypeError) as error:
        return None, [_issue("RENDER_ERROR", observed=str(error))], metrics
