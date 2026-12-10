"""PDF output checks independent of the publishing renderer/validator.

Expected text comes from redistributable example data plus the test's explicit
edits. Image truth comes from decoded source PNG pixels, never engine metadata.
The supported geometry is only the declared two-card release profile.
"""

from __future__ import annotations

import hashlib
from io import BytesIO
import math
import unicodedata

PT_PER_MM = 72.0 / 25.4
IMAGE_RELATIVE_MM = (5, 21, 70, 30)
# Frozen test expectations, independently of renderer metrics and resources.
INK_SLOTS_MM = {"card-A": (15, 40), "card-B": (110, 40)}
INK_FIELDS_MM = {
    "name": (5, 5, 70, 8), "sku": (5, 13, 70, 8),
    "description": (5, 55, 70, 23), "price": (5, 86, 70, 9),
    "spec": (5, 97, 70, 9),
}
INK_PREFIXES = {"price": "KRW ", "spec": "SPEC "}
INK_SCALE = 8  # 576 dpi. One raster pixel is at most 0.125 PDF point.


def normalized_pdf_text(value):
    return "".join(char for char in unicodedata.normalize("NFKC", str(value)) if not char.isspace())


def exact_json(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(actual, dict):
        return actual.keys() == expected.keys() and all(exact_json(actual[key], expected[key]) for key in actual)
    if isinstance(actual, list):
        return len(actual) == len(expected) and all(exact_json(a, b) for a, b in zip(actual, expected))
    return actual == expected


def _color_components(colorspace):
    while isinstance(colorspace, (list, tuple)) and len(colorspace) == 1 and isinstance(colorspace[0], (list, tuple)):
        colorspace = colorspace[0]
    items = colorspace if isinstance(colorspace, (list, tuple)) else [colorspace]
    name = getattr(items[0], "name", str(items[0])) if items else "unknown"
    if name == "DeviceRGB":
        return 3
    if name == "ICCBased" and len(items) > 1:
        return getattr(items[1], "attrs", {}).get("N")
    return None


def read_pdf(path):
    import pdfplumber

    pages = []
    with pdfplumber.open(str(path)) as document:
        for page in document.pages:
            chars = [{"text": char.get("text", ""),
                      "box": [float(char[key]) for key in ("x0", "top", "x1", "bottom")]}
                     for char in page.chars]
            images = []
            for item in page.images:
                stream = item.get("stream")
                if stream is None:
                    raise AssertionError("PDF image stream is unavailable; cannot independently check pixels")
                decoded = stream.get_data()
                filters = stream.attrs.get("Filter", [])
                filters = filters if isinstance(filters, list) else [filters]
                images.append({"box": [float(item[key]) for key in ("x0", "top", "x1", "bottom")],
                               "sha256": hashlib.sha256(decoded).hexdigest(), "bytes": len(decoded),
                               "size": list(item.get("srcsize", [])), "bits": item.get("bits"),
                               "components": _color_components(item.get("colorspace")),
                               "filters": [getattr(value, "name", str(value)) for value in filters]})
            pages.append({"width": float(page.width), "height": float(page.height), "chars": chars, "images": images})
    return {"pages": pages}


def _center_inside(box, bounds):
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3]


def _region(placement, relative):
    x, y = placement["x_mm"] + relative[0], placement["y_mm"] + relative[1]
    return [value * PT_PER_MM for value in (x, y, x + relative[2], y + relative[3])]


def _text_region(placement, field):
    return _region(placement, (field["x_mm"], field["y_mm"], field["width_mm"], field["height_mm"]))


def _literal_span(page, text, region):
    needle = normalized_pdf_text(text)
    stream, boxes = [], []
    for char in page["chars"]:
        for character in normalized_pdf_text(char["text"]):
            stream.append(character)
            boxes.append(char["box"])
    combined, start, found = "".join(stream), 0, []
    while needle:
        offset = combined.find(needle, start)
        if offset < 0:
            break
        selected = boxes[offset:offset + len(needle)]
        first = selected[0]
        # Retain every later glyph, even if it overflows into the adjacent card.
        if region[0] - 0.1 <= first[0] <= region[2] and region[1] - 3 <= first[1] <= region[3]:
            found.append([min(box[0] for box in selected), min(box[1] for box in selected),
                          max(box[2] for box in selected), max(box[3] for box in selected)])
        start = offset + 1
    return found


def inspect_ink_bounds(path, expected_data, *, slot_assignments=None):
    """Measure actual painted field pixels using PDFium, without engine imports.

    Only complete, independently text-matched PDF text objects are activated
    in an in-memory document. This excludes frames/images/neighboring fields
    without clipping overflowing text to its allowed frame. Unsupported object
    structures and missing/ambiguous text are errors, never successful checks.
    The source PDF is not changed. Font envelopes are not painted-ink evidence.
    """
    import pypdfium2 as pdfium

    assignments = slot_assignments or {"card-A": "SKU-A", "card-B": "SKU-B"}
    if set(assignments) != set(INK_SLOTS_MM) or sorted(assignments.values()) != ["SKU-A", "SKU-B"]:
        raise AssertionError("ink oracle requires the two fixed slots and both SKUs exactly once")
    records = {record["sku"]: record for record in expected_data["products"]}
    if set(records) != {"SKU-A", "SKU-B"} or len(expected_data["products"]) != 2:
        raise AssertionError("ink oracle requires exactly two expected products")
    results = []
    with pdfium.PdfDocument(str(path)) as document:
        if len(document) != 1:
            raise AssertionError("ink oracle requires exactly one page")
        page = document[0]
        width, height = page.get_size()
        if abs(width - 210 * PT_PER_MM) > 0.2 or abs(height - 297 * PT_PER_MM) > 0.2 or page.get_rotation() != 0:
            raise AssertionError("ink oracle requires an unrotated A4 page")
        textpage = page.get_textpage()
        objects = list(page.get_objects(textpage=textpage))
        if any(obj.level != 0 or obj.type == pdfium.raw.FPDF_PAGEOBJ_FORM for obj in objects):
            raise AssertionError("nested PDF form objects are not supported by this ink oracle")
        text_objects, stream = [], ""
        for index, obj in enumerate(objects):
            if obj.type != pdfium.raw.FPDF_PAGEOBJ_TEXT:
                continue
            text = normalized_pdf_text(obj.extract())
            left, bottom, right, top = obj.get_bounds()
            text_objects.append({"index": index, "text": text, "start": len(stream),
                                 "end": len(stream) + len(text),
                                 "box": [left, height - top, right, height - bottom]})
            stream += text
        textpage.close()
        for obj in objects:
            if not pdfium.raw.FPDFPageObj_SetIsActive(obj, False):
                raise AssertionError("PDFium could not isolate the field's painted objects")
        canvas_width, canvas_height = math.ceil(width * INK_SCALE), math.ceil(height * INK_SCALE)
        sx, sy = canvas_width / width, canvas_height / height
        for slot_id, sku in assignments.items():
            ox, oy = INK_SLOTS_MM[slot_id]
            for field, relative in INK_FIELDS_MM.items():
                frame = _region({"x_mm": ox, "y_mm": oy}, relative)
                needle = normalized_pdf_text(INK_PREFIXES.get(field, "") + str(records[sku][field]))
                candidates, start = [], 0
                while needle:
                    offset = stream.find(needle, start)
                    if offset < 0:
                        break
                    end = offset + len(needle)
                    selected = [obj for obj in text_objects if obj["text"] and obj["start"] < end and obj["end"] > offset]
                    if selected and selected[0]["start"] == offset and selected[-1]["end"] == end:
                        first = selected[0]["box"]
                        if frame[0] - 1 <= first[0] <= frame[2] and frame[1] - 5 <= first[1] <= frame[3]:
                            candidates.append(selected)
                    start = offset + 1
                if len(candidates) != 1:
                    raise AssertionError(f"{sku}.{field}: expected complete PDF text objects not uniquely observed")
                selected = candidates[0]
                for item in selected:
                    if not pdfium.raw.FPDFPageObj_SetIsActive(objects[item["index"]], True):
                        raise AssertionError("PDFium could not activate the expected field")
                boxes = [item["box"] for item in selected]
                # Expand beyond BOTH allowed frame and every selected object's
                # tight bounds. A crop at the frame would hide the very defect
                # this check is meant to catch.
                area = [min(frame[0], *(box[0] for box in boxes)) - 2,
                        min(frame[1], *(box[1] for box in boxes)) - 2,
                        max(frame[2], *(box[2] for box in boxes)) + 2,
                        max(frame[3], *(box[3] for box in boxes)) + 2]
                if area[0] < 0 or area[1] < 0 or area[2] > width or area[3] > height:
                    raise AssertionError(f"{sku}.{field}: painted extent reaches beyond the observable page")
                crop = (area[0], height - area[3], width - area[2], area[1])
                crop_left, crop_top = math.ceil(crop[0] * INK_SCALE), math.ceil(crop[3] * INK_SCALE)
                bitmap = page.render(scale=INK_SCALE, crop=crop, grayscale=True,
                                     fill_color=(255, 255, 255, 255), draw_annots=False,
                                     may_draw_forms=False)
                raster = bitmap.to_pil().copy()
                bitmap.close()
                # Include faint antialias coverage (luminance below 250/255).
                # At most one pixel of sampling uncertainty is allowed below.
                ink = raster.point(lambda value: 255 if value < 250 else 0)
                pixels = ink.getbbox()
                if pixels is None:
                    raise AssertionError(f"{sku}.{field}: expected text has no observable painted pixels")
                box = [(crop_left + pixels[0]) / sx, (crop_top + pixels[1]) / sy,
                       (crop_left + pixels[2]) / sx, (crop_top + pixels[3]) / sy]
                tolerance = 1 / INK_SCALE
                fits = (box[0] >= frame[0] - tolerance and box[1] >= frame[1] - tolerance
                        and box[2] <= frame[2] + tolerance and box[3] <= frame[3] + tolerance)
                results.append({"sku": sku, "slot_id": slot_id, "field": field,
                                "frame_pt": frame, "ink_bbox_pt": box, "fits": fits,
                                "raster_scale": INK_SCALE, "sampling_tolerance_pt": tolerance,
                                "ink_mask_sha256": hashlib.sha256(ink.tobytes()).hexdigest()})
                for item in selected:
                    if not pdfium.raw.FPDFPageObj_SetIsActive(objects[item["index"]], False):
                        raise AssertionError("PDFium could not reset the isolated field")
    return results


def assert_pdf_matches(testcase, path, expected_data, layout, resources_root, *,
                       slot_assignments=None, slot_origins_mm=None):
    """Assert complete text, positions and source-bound RGB images; return PDF facts."""
    from PIL import Image

    pdf = read_pdf(path)
    ink_checks = inspect_ink_bounds(path, expected_data, slot_assignments=slot_assignments)
    for check in ink_checks:
        testcase.assertTrue(check["fits"], f"actual painted text escapes its fixed frame: {check}")
    pdf["ink_checks"] = ink_checks
    testcase.assertEqual(len(pdf["pages"]), 1, "fixed-card profile requires exactly one page")
    page = pdf["pages"][0]
    for actual, wanted in zip((page["width"], page["height"]), layout["page_mm"]):
        testcase.assertAlmostEqual(actual, wanted * PT_PER_MM, delta=0.2)
    records = expected_data["products"]
    testcase.assertEqual(len(records), 2)
    testcase.assertEqual(len(page["images"]), 2)
    slots = {item["id"]: item for item in layout["placements"]}
    assignments = slot_assignments if slot_assignments is not None else {key: item["sku"] for key, item in slots.items()}
    testcase.assertEqual(set(assignments), set(slots), "expected slot inventory must be complete")
    testcase.assertEqual(sorted(assignments.values()), sorted(record["sku"] for record in records),
                         "expected assignment must contain every SKU exactly once")
    placements = {}
    for slot_id, sku in assignments.items():
        origin = (slot_origins_mm[slot_id] if slot_origins_mm is not None
                  else (slots[slot_id]["x_mm"], slots[slot_id]["y_mm"]))
        placements[sku] = {"x_mm": origin[0], "y_mm": origin[1]}
    for record in records:
        sku = record["sku"]
        placement = placements[sku]
        for name, field in layout["text_regions"].items():
            region = _text_region(placement, field)
            expected_text = field.get("prefix", "") + str(record[name])
            matches = _literal_span(page, expected_text, region)
            testcase.assertEqual(len(matches), 1, f"{sku}.{name}: full text not uniquely observed")
            box = matches[0]
            # Keep the independent full-text/font-envelope check; the separate
            # raster check above decides actual painted-ink containment.
            testcase.assertGreaterEqual(box[0], region[0] - 0.05, f"{sku}.{name}: left overflow")
            testcase.assertLessEqual(box[2], region[2] + 0.05, f"{sku}.{name}: right overflow")
            testcase.assertGreaterEqual(box[1], region[1] - 2.5, f"{sku}.{name}: top overflow")
            testcase.assertLessEqual(box[3], region[3] + 1.42, f"{sku}.{name}: bottom overflow")
            actual_text = "".join(char["text"] for char in page["chars"] if _center_inside(char["box"], region))
            testcase.assertEqual(normalized_pdf_text(actual_text), normalized_pdf_text(expected_text),
                                 f"{sku}.{name}: field contains missing or extra visible text")
        image_region = _region(placement, IMAGE_RELATIVE_MM)
        images = [image for image in page["images"] if _center_inside(image["box"], image_region)]
        testcase.assertEqual(len(images), 1, f"{sku}: image count")
        rendered = images[0]
        source_bytes = resources_root.joinpath("assets", record["image"]).read_bytes()
        with Image.open(BytesIO(source_bytes)) as source:
            testcase.assertEqual(source.mode, "RGB")
            wanted_size = list(source.size)
            wanted_pixels = source.convert("RGB").tobytes()
        testcase.assertEqual(rendered["size"], wanted_size, f"{sku}: wrong image dimensions")
        testcase.assertEqual(rendered["components"], 3, f"{sku}: unsupported color representation")
        testcase.assertEqual(rendered["bits"], 8)
        testcase.assertTrue(set(rendered["filters"]).issubset({"FlateDecode"}), "lossy PDF image encoding is unverified")
        testcase.assertEqual(rendered["bytes"], len(wanted_pixels))
        testcase.assertEqual(rendered["sha256"], hashlib.sha256(wanted_pixels).hexdigest(), f"{sku}: wrong source image")
        for actual, wanted in zip(rendered["box"], image_region):
            testcase.assertAlmostEqual(actual, wanted, delta=0.2, msg=f"{sku}: image placement")
    return pdf


def assert_card_preserved(testcase, before_pdf, after_pdf, layout, sku="SKU-B"):
    placement = next(item for item in layout["placements"] if item["sku"] == sku)
    bounds = _region(placement, (0, 0, *layout["card_mm"]))

    def snapshot(pdf):
        page = pdf["pages"][0]
        chars = [(char["text"], char["box"]) for char in page["chars"] if _center_inside(char["box"], bounds)]
        images = [(image["sha256"], image["box"]) for image in page["images"] if _center_inside(image["box"], bounds)]
        return chars, images

    for old_items, new_items in zip(snapshot(before_pdf), snapshot(after_pdf)):
        testcase.assertEqual(len(old_items), len(new_items), f"{sku}: glyph/image count changed")
        for old, new in zip(old_items, new_items):
            testcase.assertEqual(old[0], new[0], f"{sku}: glyph/image content changed")
            for first, second in zip(old[1], new[1]):
                testcase.assertAlmostEqual(first, second, delta=0.02, msg=f"{sku}: position changed")


def assert_card_translated(testcase, before_pdf, after_pdf, *, before_origin_mm,
                           after_origin_mm, card_size_mm=(80, 110), sku="SKU-B"):
    """Check a moved, otherwise untouched card against independently fixed origins."""
    def snapshot(pdf, origin):
        placement = {"x_mm": origin[0], "y_mm": origin[1]}
        bounds = _region(placement, (0, 0, *card_size_mm))
        ox, oy = origin[0] * PT_PER_MM, origin[1] * PT_PER_MM

        def local(box):
            return [box[0] - ox, box[1] - oy, box[2] - ox, box[3] - oy]

        page = pdf["pages"][0]
        chars = [(char["text"], local(char["box"])) for char in page["chars"] if _center_inside(char["box"], bounds)]
        images = [(image["sha256"], local(image["box"])) for image in page["images"] if _center_inside(image["box"], bounds)]
        return chars, images

    for old_items, new_items in zip(snapshot(before_pdf, before_origin_mm), snapshot(after_pdf, after_origin_mm)):
        testcase.assertEqual(len(old_items), len(new_items), f"{sku}: moved card lost or gained glyphs/images")
        for old, new in zip(old_items, new_items):
            testcase.assertEqual(old[0], new[0], f"{sku}: moved card changed content")
            for first, second in zip(old[1], new[1]):
                testcase.assertAlmostEqual(first, second, delta=0.02, msg=f"{sku}: movement was not the declared translation")
