"""State and operation contracts for card and catalog-table workspaces."""

from __future__ import annotations

import base64
import binascii
import copy
from importlib.resources import files
import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata

from .alternatives import compare_layouts, select_layout
from .render import VALIDATION_POLICY, load_example, render
from .store import request_hash, sha256
from .table_render import PROFILE as TABLE_PROFILE, VALIDATION_POLICY as TABLE_POLICY, render_table

PROFILE = "fixed-card-a4@2"
LEGACY_PROFILE = "fixed-card-a4@1"
MAX_TABLE_ROWS = 100
ROW_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,15}")
ROW_FIELDS = {"name", "price", "spec"}
DEFAULT_SLOTS = {"card-A": "SKU-A", "card-B": "SKU-B"}
SKU_ORDER = ("SKU-A", "SKU-B")
SKUS = set(SKU_ORDER)
EDITABLE = {"name", "price", "spec", "description", "image"}
PRODUCT_FIELDS = EDITABLE | {"sku"}
ASSET_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,59}\.png")
OPERATION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}")


class DomainError(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details


def error_result(code, message, details=None):
    return {"ok": False, "error": {"code": code, "message": message, **(details or {})}}


def capabilities():
    return json.loads(files(__package__).joinpath("capability.json").read_text(encoding="utf-8"))


def shape(value, required=(), optional=()):
    if not isinstance(value, dict):
        raise DomainError("INVALID_REQUEST", "Expected a JSON object.")
    missing = set(required) - value.keys()
    unknown = value.keys() - set(required) - set(optional)
    if missing or unknown:
        raise DomainError("INVALID_REQUEST", "Unexpected request fields.",
                          missing=sorted(missing), unknown=sorted(unknown))


def identifier(value, field):
    if not isinstance(value, str) or not value:
        raise DomainError("INVALID_REQUEST", f"{field} must be a nonempty string.")
    return value


def operation_id(value):
    if not isinstance(value, str) or not OPERATION_ID.fullmatch(value):
        raise DomainError("INVALID_OPERATION_ID", "Use 1–96 ASCII letters, digits, or ._:-.")
    return value


def edit_reference(kind, identifier):
    return {"kind": kind, "id": identifier, "request_field": f"base_{kind}_id"}


def effective_slots(record):
    """Read α1 default placement without changing its stored payload or receipt."""
    if record.get("profile") not in (LEGACY_PROFILE, PROFILE):
        raise DomainError("UNSUPPORTED_PROFILE", "This workspace uses an unsupported placement profile.")
    mapping = record.get("slot_assignments")
    if "slot_assignments" not in record and record.get("profile") == LEGACY_PROFILE:
        return dict(DEFAULT_SLOTS)
    if (not isinstance(mapping, dict) or mapping.keys() != DEFAULT_SLOTS.keys()
            or not all(isinstance(sku, str) for sku in mapping.values())
            or set(mapping.values()) != SKUS):
        raise DomainError("PLACEMENT_INVALID", "Expected each fixed slot and SKU exactly once.")
    return dict(mapping)


def document_problem(data):
    """Explain an unsupported document shape with a pointer into request.data."""
    if set(data) != {"schema_version", "products"}:
        required = {"schema_version", "products"}
        return {"path": "", "expected": "v1 document object",
                "missing": sorted(required - data.keys()), "unknown": sorted(data.keys() - required)}
    if type(data["schema_version"]) is not int or data["schema_version"] != 1:
        return {"path": "/schema_version", "expected": 1, "observed": data["schema_version"]}
    products = data["products"]
    if not isinstance(products, list) or len(products) != len(SKU_ORDER):
        return {"path": "/products", "expected": list(SKU_ORDER)}
    for index, (record, sku) in enumerate(zip(products, SKU_ORDER)):
        path = f"/products/{index}"
        if not isinstance(record, dict):
            return {"path": path, "sku": sku, "expected": "product object"}
        if set(record) != PRODUCT_FIELDS:
            return {"path": path, "sku": sku, "expected": "fixed product fields",
                    "missing": sorted(PRODUCT_FIELDS - record.keys()),
                    "unknown": sorted(record.keys() - PRODUCT_FIELDS)}
        if record["sku"] != sku:
            return {"path": f"{path}/sku", "expected": sku, "observed": record["sku"]}
    return None


def checked_row_id(value, path):
    if not isinstance(value, str) or not ROW_ID.fullmatch(value):
        raise DomainError("INVALID_ROW_ID", "Use 1–16 ASCII letters, digits, hyphens or underscores; start with a letter or digit.",
                          path=path)
    return value


def check_row_fields(values, path):
    for field, value in values.items():
        if (not isinstance(value, str) or not value.strip() or len(value) > 256
                or any(ch != "\n" and unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for ch in value)):
            raise DomainError("INVALID_ROW_VALUE", "Use literal, nonempty text up to 256 characters. LF is the only supported control.",
                              path=f"{path}/{field}")
        if field == "price" and not re.fullmatch(r"[0-9]{1,12}", value):
            raise DomainError("INVALID_ROW_VALUE", "Price must be a string of 1–12 ASCII digits.",
                              path=f"{path}/price")


def check_row(row, path):
    shape(row, {"id"} | ROW_FIELDS)
    checked_row_id(row["id"], f"{path}/id")
    check_row_fields({field: row[field] for field in sorted(ROW_FIELDS)}, path)


def check_table(data, path="/data"):
    shape(data, ("schema_version", "rows"))
    if type(data["schema_version"]) is not int or data["schema_version"] != 1:
        raise DomainError("UNSUPPORTED_DOCUMENT", "Use catalog table schema version 1.", path=f"{path}/schema_version")
    rows = data["rows"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_TABLE_ROWS:
        raise DomainError("TABLE_ROW_LIMIT", f"Supply 1–{MAX_TABLE_ROWS} ordered rows.", path=f"{path}/rows")
    seen = set()
    for index, row in enumerate(rows):
        row_path = f"{path}/rows/{index}"
        check_row(row, row_path)
        if row["id"] in seen:
            raise DomainError("DUPLICATE_ROW_ID", "Row IDs must be unique.", path=f"{row_path}/id", row_id=row["id"])
        seen.add(row["id"])


class Engine:
    def __init__(self, store, workspace):
        self.store = store
        self.workspace = workspace

    def run(self, command, request):
        if command == "inspect":
            return self.inspect(request)
        if command == "status":
            shape(request, ("operation_id",))
            op = operation_id(request["operation_id"])
            receipt = self.store.lookup_receipt(op)
            if receipt is None:
                raise DomainError("OPERATION_UNKNOWN", "No completed receipt for this operation.",
                                  operation_id=op,
                                  next_action="retry_original_request_with_same_operation_id_if_known")
            return {"ok": True, "operation_id": op, "receipt": receipt}

        op = operation_id(request.get("operation_id"))
        handler = {
            "init": self.initialize,
            "patch": self.patch,
            "swap-slots": self.swap_slots,
            "insert-row": self.insert_row,
            "edit-row": self.edit_row,
            "move-row": self.move_row,
            "plan-table-edits": self.plan_table_edits,
            "compare-layouts": lambda request: compare_layouts(self, request),
            "select-layout": lambda request: select_layout(self, request),
            "validate": self.validate,
            "commit": self.commit,
            "export": self.export,
        }[command]

        def perform(_store):
            try:
                with self.store.transaction():
                    response = handler(request)
                return {"ok": True, "operation_id": op, **response}
            except DomainError as exc:
                details = {**exc.details, "correction_requires_new_operation_id": True}
                return {"operation_id": op, **error_result(exc.code, str(exc), details)}

        result, _ = self.store.execute(op, {"command": command, "request": request}, perform)
        return result

    def fetch(self, kind, value):
        ref = identifier(value, f"{kind}_id")
        record = self.store.get(kind, ref)
        if record is None:
            raise DomainError(f"{kind.upper()}_UNKNOWN", f"Unknown {kind} reference.", reference=ref)
        return record

    def head(self):
        head = self.store.get("meta", "head")
        if head is None:
            raise DomainError("NOT_INITIALIZED", "Initialize this workspace first.")
        return self.fetch("revision", head["revision_id"])

    def inspect(self, request):
        shape(request, optional=("candidate_id", "revision_id"))
        if len(request) > 1:
            raise DomainError("INVALID_REQUEST", "Select at most one candidate or revision.")
        head = self.head()
        registry = self.store.get("meta", "assets")
        if "candidate_id" in request:
            kind = "candidate"
            current = self.fetch("candidate", request["candidate_id"])
        elif "revision_id" in request:
            kind = "revision"
            current = self.fetch("revision", request["revision_id"])
        else:
            kind = "revision"
            current = head
        table = current["profile"] == TABLE_PROFILE
        return {"ok": True, "active_profile": TABLE_PROFILE if table else PROFILE, "head_revision_id": head["revision_id"],
                "approved_assets": registry["approved"], **current,
                "reference": edit_reference(kind, current[f"{kind}_id"]),
                **({} if table else {"slot_assignments": effective_slots(current)})}

    def initialize(self, request):
        shape(request, ("operation_id",), ("example", "data", "assets", "approved_assets", "profile"))
        if self.store.get("meta", "head") is not None:
            raise DomainError("ALREADY_INITIALIZED", "This workspace already has a revision.")
        profile = request.get("profile", PROFILE)
        if profile == TABLE_PROFILE:
            return self.initialize_table(request)
        if profile != PROFILE:
            raise DomainError("UNSUPPORTED_PROFILE", "Choose a supported profile.", profiles=[PROFILE, TABLE_PROFILE])
        request = {key: value for key, value in request.items() if key != "profile"}
        if request.get("example") is True:
            shape(request, ("operation_id", "example"))
            data, asset_bytes, approved = load_example()
        else:
            shape(request, ("operation_id", "data", "assets", "approved_assets"))
            data, approved = request["data"], request["approved_assets"]
            asset_bytes = self.decode_assets(request["assets"])
        if not isinstance(data, dict):
            raise DomainError("INVALID_DOCUMENT", "Expected document data as a JSON object.")
        digests = {name: self.store.put_blob(content) for name, content in asset_bytes.items()}
        normalized = self.approvals(approved, digests)
        registry = {"hashes": digests, "approved": normalized}
        pdf, diagnostics, _ = self.check(data, registry, DEFAULT_SLOTS)
        if diagnostics or pdf is None:
            raise DomainError("INITIAL_VALIDATION_FAILED", "Initial document did not validate.",
                              diagnostics=diagnostics)
        self.store.put("meta", "assets", registry)
        revision = self.save_revision(data, registry, self.save_artifact(pdf), 0, DEFAULT_SLOTS)
        return {**revision, "reference": edit_reference("revision", revision["revision_id"])}

    def initialize_table(self, request):
        if request.get("example") is True:
            shape(request, ("operation_id", "profile", "example"))
            data = json.loads(files(__package__).joinpath("resources", "table-example.json").read_text(encoding="utf-8"))
        else:
            shape(request, ("operation_id", "profile", "data"))
            data = request["data"]
        check_table(data)
        pdf, diagnostics, metrics = self.check_table_layout(data)
        if diagnostics or pdf is None:
            raise DomainError("INITIAL_VALIDATION_FAILED", "Initial table did not validate.", diagnostics=diagnostics)
        registry = {"hashes": {}, "approved": {}}
        self.store.put("meta", "assets", registry)
        pagination = {**metrics["pagination"], "moved_rows": []}
        revision = self.save_revision(data, registry, self.save_artifact(pdf), 0, None,
                                      profile=TABLE_PROFILE, pagination=pagination)
        return {**revision, "reference": edit_reference("revision", revision["revision_id"])}

    @staticmethod
    def decode_assets(values):
        if not isinstance(values, dict) or not 2 <= len(values) <= 16:
            raise DomainError("INVALID_ASSETS", "Provide 2–16 named PNG assets.")
        assets = {}
        for name, content in values.items():
            if not ASSET_NAME.fullmatch(name):
                raise DomainError("INVALID_ASSET_ID", "Asset IDs are lowercase PNG basenames.")
            shape(content, ("base64", "sha256"))
            payload = content["base64"]
            if not isinstance(payload, str) or len(payload) > 11_184_812:
                raise DomainError("INVALID_ASSET", "Expected base64 PNG up to 8 MiB.", asset_id=name)
            try:
                decoded = base64.b64decode(payload, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise DomainError("INVALID_ASSET", "Asset is not valid base64.", asset_id=name) from exc
            if len(decoded) > 8 * 1024 * 1024 or sha256(decoded) != content["sha256"]:
                raise DomainError("ASSET_INTEGRITY", "Asset size or SHA-256 mismatch.", asset_id=name)
            assets[name] = decoded
        return assets

    @staticmethod
    def approvals(approved, digests):
        if not isinstance(approved, dict) or set(approved) != SKUS:
            raise DomainError("INVALID_ASSET_APPROVALS", "Both SKU-A and SKU-B require an asset list.")
        normalized = {}
        for sku, refs in approved.items():
            if isinstance(refs, list) and all(isinstance(name, str) and name in digests for name in refs):
                refs = {name: digests[name] for name in refs}
            if (not isinstance(refs, dict) or not refs
                    or any(name not in digests or digests[name] != digest for name, digest in refs.items())):
                raise DomainError("INVALID_ASSET_APPROVALS", "Approval must refer to registered PNG bytes.", sku=sku)
            normalized[sku] = refs
        return normalized

    def edit_base(self, request):
        head = self.head()
        if ("base_revision_id" in request) == ("base_candidate_id" in request):
            raise DomainError("INVALID_REQUEST", "Supply exactly one base revision or candidate.")
        if "base_candidate_id" in request:
            parent = self.fetch("candidate", request["base_candidate_id"])
            parent_id, base = parent["candidate_id"], parent["base_revision_id"]
        else:
            parent = self.fetch("revision", request["base_revision_id"])
            parent_id = base = parent["revision_id"]
        if base != head["revision_id"]:
            raise DomainError("STALE_REVISION", "Re-read head before applying the change.",
                              head_revision_id=head["revision_id"])
        if parent["profile"] == LEGACY_PROFILE and head["profile"] != LEGACY_PROFILE:
            raise DomainError("UNSUPPORTED_PROFILE", "A legacy candidate cannot edit an upgraded head.")
        return parent, parent_id, base

    def patch(self, request):
        shape(request, ("operation_id", "changes"), ("base_revision_id", "base_candidate_id"))
        parent, parent_id, base = self.edit_base(request)
        mapping = effective_slots(parent)
        data = copy.deepcopy(parent["data"])
        products = {item["sku"]: item for item in data["products"]}
        changes = request["changes"]
        if not isinstance(changes, list) or not 1 <= len(changes) <= 10:
            raise DomainError("INVALID_REQUEST", "Provide 1–10 field edits.")
        seen = set()
        for edit in changes:
            shape(edit, ("sku", "field", "value"))
            sku = identifier(edit["sku"], "sku")
            field = identifier(edit["field"], "field")
            value = edit["value"]
            if sku not in products or field not in EDITABLE:
                raise DomainError("UNSUPPORTED_PATCH", "The specified object or field is outside the profile.",
                                  sku=sku, field=field, allowed_skus=list(SKU_ORDER),
                                  allowed_fields=sorted(EDITABLE),
                                  next_action="inspect_document_and_choose_supported_field")
            if (sku, field) in seen or not isinstance(value, str) or len(value) > 4096:
                raise DomainError("INVALID_PATCH_VALUE", "Use one string edit per field, up to 4096 characters.",
                                  sku=sku, field=field)
            seen.add((sku, field))
            products[sku][field] = value
        candidate = self.save_candidate(data, mapping, parent_id, base)
        return {**candidate, "changed": [{"sku": sku, "field": field} for sku, field in sorted(seen)]}

    def swap_slots(self, request):
        shape(request, ("operation_id", "slot_ids"), ("base_revision_id", "base_candidate_id"))
        slots = request["slot_ids"]
        if (not isinstance(slots, list) or len(slots) != 2
                or not all(isinstance(slot, str) for slot in slots)
                or set(slots) != DEFAULT_SLOTS.keys()):
            raise DomainError("INVALID_SLOT_PAIR", "Supply card-A and card-B exactly once.",
                              allowed_slot_ids=sorted(DEFAULT_SLOTS))
        parent, parent_id, base = self.edit_base(request)
        mapping = effective_slots(parent)
        first, second = slots
        mapping[first], mapping[second] = mapping[second], mapping[first]
        return self.save_candidate(parent["data"], mapping, parent_id, base)

    def table_edit_base(self, request):
        parent, parent_id, base = self.edit_base(request)
        if parent["profile"] != TABLE_PROFILE:
            raise DomainError("UNSUPPORTED_PROFILE", "This command requires a catalog-table workspace.",
                              profile=parent["profile"], expected_profile=TABLE_PROFILE)
        return copy.deepcopy(parent["data"]), parent_id, base

    def insert_row(self, request):
        shape(request, ("operation_id", "row"), ("base_revision_id", "base_candidate_id", "before_id"))
        data, parent, base = self.table_edit_base(request)
        row = request["row"]
        check_row(row, "/row")
        rows = data["rows"]
        ids = [item["id"] for item in rows]
        if row["id"] in ids:
            raise DomainError("DUPLICATE_ROW_ID", "The row ID already exists.", row_id=row["id"])
        if len(rows) == MAX_TABLE_ROWS:
            raise DomainError("TABLE_ROW_LIMIT", f"A table can contain up to {MAX_TABLE_ROWS} rows.")
        index = len(rows)
        if "before_id" in request:
            before = checked_row_id(request["before_id"], "/before_id")
            if before not in ids:
                raise DomainError("ROW_UNKNOWN", "The before_id row does not exist.", row_id=before)
            index = ids.index(before)
        rows.insert(index, row)
        return self.save_candidate(data, None, parent, base, profile=TABLE_PROFILE)

    def edit_row(self, request):
        shape(request, ("operation_id", "row_id", "changes"), ("base_revision_id", "base_candidate_id"))
        data, parent, base = self.table_edit_base(request)
        row_id = checked_row_id(request["row_id"], "/row_id")
        changes = request["changes"]
        shape(changes, optional=ROW_FIELDS)
        if not changes:
            raise DomainError("INVALID_REQUEST", "Supply at least one changed field.")
        check_row_fields(changes, "/changes")
        row = next((item for item in data["rows"] if item["id"] == row_id), None)
        if row is None:
            raise DomainError("ROW_UNKNOWN", "The row does not exist.", row_id=row_id)
        row.update(changes)
        return self.save_candidate(data, None, parent, base, profile=TABLE_PROFILE)

    def move_row(self, request):
        shape(request, ("operation_id", "row_id", "before_id"), ("base_revision_id", "base_candidate_id"))
        data, parent, base = self.table_edit_base(request)
        row_id = checked_row_id(request["row_id"], "/row_id")
        before_id = checked_row_id(request["before_id"], "/before_id")
        rows = data["rows"]
        ids = [row["id"] for row in rows]
        for field, value in (("row_id", row_id), ("before_id", before_id)):
            if value not in ids:
                raise DomainError("ROW_UNKNOWN", "The requested row does not exist.",
                                  path=f"/{field}", row_id=value)
        if row_id == before_id:
            raise DomainError("INVALID_MOVE_ANCHOR", "Choose a different row as the anchor.", path="/before_id")
        source_index, anchor_index = ids.index(row_id), ids.index(before_id)
        if source_index + 1 == anchor_index:
            raise DomainError("ROW_ORDER_UNCHANGED", "The row already immediately precedes the anchor.", path="/before_id")
        row = rows.pop(source_index)
        if source_index < anchor_index:
            anchor_index -= 1
        rows.insert(anchor_index, row)
        return self.save_candidate(data, None, parent, base, profile=TABLE_PROFILE)

    def plan_table_edits(self, request):
        shape(request, ("operation_id", "base_revision_id", "before", "after"))
        current, _, base = self.table_edit_base(request)
        before, after = request["before"], request["after"]
        check_table(before, "/before")
        check_table(after, "/after")
        if before != current:
            raise DomainError("TABLE_BASE_MISMATCH", "The previous table must match the current committed data.",
                              path="/before", base_revision_id=base)
        before_ids = [row["id"] for row in before["rows"]]
        after_ids = [row["id"] for row in after["rows"]]
        old, new = set(before_ids), set(after_ids)
        if old - new:
            raise DomainError("ROW_DELETED", "A cell-edit plan cannot remove or replace row IDs.",
                              path="/after/rows", removed_ids=sorted(old - new), added_ids=sorted(new - old))
        if new - old:
            raise DomainError("ROW_ADDED", "A cell-edit plan cannot add row IDs.",
                              path="/after/rows", added_ids=sorted(new - old))
        if before_ids != after_ids:
            raise DomainError("ROW_ORDER_CHANGED", "A cell-edit plan requires rows in the original order.",
                              path="/after/rows")

        edits = []
        for original, revised in zip(before["rows"], after["rows"]):
            changes = {field: revised[field] for field in sorted(ROW_FIELDS) if original[field] != revised[field]}
            if changes:
                edits.append({"row_id": original["id"], "changes": changes})
        return {"profile": TABLE_PROFILE, "base_revision_id": base, "reference": edit_reference("revision", base),
                "changed_cells": sum(len(edit["changes"]) for edit in edits), "edits": edits}

    def save_candidate(self, data, mapping, parent_id, base, *, profile=PROFILE):
        registry = self.store.get("meta", "assets")
        placement = {} if profile == TABLE_PROFILE else {"slot_assignments": mapping}
        payload = {"profile": profile, "base_revision_id": base, "parent_id": parent_id, "data": data,
                   **placement,
                   "data_sha256": request_hash(data), "asset_registry_sha256": request_hash(registry)}
        checksum = request_hash(payload)
        candidate_id = f"cand-{checksum}"
        payload.update(candidate_id=candidate_id, candidate_sha256=checksum)
        self.store.put("candidate", candidate_id, payload)
        return {"candidate_id": candidate_id, "candidate_sha256": checksum, "base_revision_id": base,
                "parent_id": parent_id, "data_sha256": payload["data_sha256"],
                "reference": edit_reference("candidate", candidate_id),
                **placement,
                "required_action": "validate"}

    def check(self, data, registry, mapping):
        problem = document_problem(data)
        if problem is not None:
            return None, [{"code": "UNSUPPORTED_DOCUMENT", **problem}], {}
        products = data["products"]
        available = {}
        diagnostics = []
        slot_by_sku = {sku: slot_id for slot_id, sku in mapping.items()}
        for record in products:
            sku, name = record["sku"], record["image"]
            asset = registry["approved"][sku].get(name) if isinstance(name, str) else None
            if not asset:
                diagnostics.append({"code": "IMAGE_BINDING_MISMATCH", "sku": sku, "field": "image",
                                    "slot_id": slot_by_sku[sku],
                                    "observed": name, "expected": sorted(registry["approved"][sku]),
                                    "next_action": "select_approved_asset"})
                continue
            content = self.store.get_blob(asset)
            if content is None or sha256(content) != asset:
                diagnostics.append({"code": "IMAGE_INTEGRITY", "sku": sku, "field": "image",
                                    "slot_id": slot_by_sku[sku]})
            else:
                available[name] = content
        if diagnostics:
            return None, diagnostics, {}
        with tempfile.TemporaryDirectory(prefix="render-", dir=self.workspace) as directory:
            return render(data, available, Path(directory) / "job", slot_assignments=mapping)

    def check_table_layout(self, data):
        with tempfile.TemporaryDirectory(prefix="render-", dir=self.workspace) as directory:
            return render_table(data, Path(directory) / "job")

    def validate(self, request):
        shape(request, ("operation_id", "candidate_id"))
        candidate = self.fetch("candidate", request["candidate_id"])
        registry = self.store.get("meta", "assets")
        if request_hash(registry) != candidate["asset_registry_sha256"]:
            raise DomainError("VALIDATION_STALE", "The candidate asset registry does not match.")
        if candidate["profile"] == TABLE_PROFILE:
            pdf, diagnostics, metrics = self.check_table_layout(candidate["data"])
            policy, profile = TABLE_POLICY, TABLE_PROFILE
            details = {}
            if not diagnostics and pdf is not None:
                previous = self.fetch("revision", candidate["base_revision_id"])["pagination"]["row_pages"]
                current = metrics["pagination"]["row_pages"]
                moved = [{"row_id": row["id"], "from_page": previous[row["id"]], "to_page": current[row["id"]]}
                         for row in candidate["data"]["rows"]
                         if row["id"] in previous and previous[row["id"]] != current[row["id"]]]
                details["pagination"] = {**metrics["pagination"], "moved_rows": moved}
        else:
            mapping = effective_slots(candidate)
            pdf, diagnostics, metrics = self.check(candidate["data"], registry, mapping)
            policy, profile = VALIDATION_POLICY, PROFILE
            details = {"slot_assignments": mapping}
        for diagnostic in diagnostics:
            if diagnostic["code"] in {"TEXT_OVERFLOW", "DESCRIPTION_OVERFLOW"}:
                diagnostic.setdefault("next_action", "use_an_approved_value_and_validate_new_candidate")
        passed = not diagnostics and pdf is not None
        artifact = self.save_artifact(pdf) if passed else None
        validation = {"candidate_id": candidate["candidate_id"], "candidate_sha256": candidate["candidate_sha256"],
                      "validation_policy": policy,
                      "profile": profile, **details, "passed": passed, "artifact_id": artifact,
                      "diagnostics": diagnostics, "metrics": metrics}
        validation_id = f"val-{request_hash(validation)}"
        validation["validation_id"] = validation_id
        self.store.put("validation", validation_id, validation)
        return validation

    def commit(self, request):
        shape(request, ("operation_id", "candidate_id", "validation_id"))
        candidate = self.fetch("candidate", request["candidate_id"])
        evidence = self.fetch("validation", request["validation_id"])
        if (evidence["candidate_id"] != candidate["candidate_id"]
                or evidence["candidate_sha256"] != candidate["candidate_sha256"]):
            raise DomainError("VALIDATION_STALE", "Validate this exact candidate before committing.",
                              candidate_id=candidate["candidate_id"], validation_id=evidence["validation_id"],
                              validated_candidate_id=evidence["candidate_id"],
                              next_action="validate_current_candidate")
        is_table = candidate["profile"] == TABLE_PROFILE
        policy = TABLE_POLICY if is_table else VALIDATION_POLICY
        if evidence.get("validation_policy") != policy:
            raise DomainError("VALIDATION_STALE", "Validate this candidate under the current PDF text bounds policy.",
                              candidate_id=candidate["candidate_id"], validation_id=evidence["validation_id"],
                              observed_validation_policy=evidence.get("validation_policy"),
                              expected_validation_policy=policy,
                              next_action="validate_current_candidate")
        mapping = None
        if not is_table:
            mapping = effective_slots(candidate)
            lacks_current_placement = "slot_assignments" not in evidence and candidate["profile"] != LEGACY_PROFILE
            if lacks_current_placement or effective_slots(evidence) != mapping:
                raise DomainError("VALIDATION_STALE", "Validation does not cover the candidate placement.",
                                  candidate_id=candidate["candidate_id"], validation_id=evidence["validation_id"],
                                  next_action="validate_current_candidate")
        if not evidence["passed"]:
            raise DomainError("VALIDATION_FAILED", "This candidate has blocking diagnostics.",
                              diagnostics=evidence["diagnostics"])
        head = self.head()
        if candidate["base_revision_id"] != head["revision_id"]:
            raise DomainError("STALE_REVISION", "The candidate is based on a different head.",
                              head_revision_id=head["revision_id"])
        if candidate["profile"] == LEGACY_PROFILE and head["profile"] != LEGACY_PROFILE:
            raise DomainError("UNSUPPORTED_PROFILE", "Legacy validation cannot publish over an upgraded head.")
        registry = self.store.get("meta", "assets")
        if request_hash(registry) != candidate["asset_registry_sha256"]:
            raise DomainError("VALIDATION_STALE", "The candidate asset registry does not match.")
        self.artifact_bytes(evidence["artifact_id"])
        location = {"pagination": evidence["pagination"]} if is_table else {}
        revision = self.save_revision(candidate["data"], registry, evidence["artifact_id"],
                                      head["revision"] + 1, mapping, parent_id=head["revision_id"],
                                      validation_id=evidence["validation_id"], candidate_id=candidate["candidate_id"],
                                      profile=TABLE_PROFILE if is_table else PROFILE, **location)
        return {"status": "committed", **revision,
                "reference": edit_reference("revision", revision["revision_id"])}

    def save_revision(self, data, registry, artifact_id, revision, mapping, *, profile=PROFILE, **links):
        placement = {} if profile == TABLE_PROFILE else {"slot_assignments": mapping}
        payload = {"revision": revision, "artifact_id": artifact_id, "data": data, "profile": profile,
                   **placement,
                   "data_sha256": request_hash(data), "asset_registry_sha256": request_hash(registry), **links}
        revision_id = f"rev-{request_hash(payload)}"
        payload["revision_id"] = revision_id
        self.store.put("revision", revision_id, payload)
        self.store.put("meta", "head", {"revision_id": revision_id}, mutable=True)
        return payload

    def save_artifact(self, pdf):
        digest = self.store.put_blob(pdf)
        ref = f"pdf-{digest}"
        self.store.put("artifact", ref, {"sha256": digest, "media_type": "application/pdf", "bytes": len(pdf)})
        return ref

    def artifact_bytes(self, ref):
        record = self.fetch("artifact", ref)
        pdf = self.store.get_blob(record["sha256"])
        if pdf is None or sha256(pdf) != record["sha256"]:
            raise DomainError("ARTIFACT_INTEGRITY", "The recorded PDF bytes do not match.")
        return pdf, record

    def export(self, request):
        shape(request, ("operation_id", "revision_id"))
        revision = self.fetch("revision", request["revision_id"])
        ref = revision["artifact_id"]
        pdf, record = self.artifact_bytes(ref)
        directory = self.workspace / "exports"
        directory.mkdir(exist_ok=True)
        target = directory / f"{ref}.pdf"
        if directory.resolve() != directory or target.is_symlink():
            raise DomainError("EXPORT_CONFLICT", "The export path must stay inside this workspace.", path=str(target))
        if target.exists():
            if not target.is_file() or sha256(target.read_bytes()) != record["sha256"]:
                raise DomainError("EXPORT_CONFLICT", "An existing export has different bytes.", path=str(target))
        else:
            with tempfile.NamedTemporaryFile(dir=directory, suffix=".pending", delete=False) as handle:
                staged = Path(handle.name)
                handle.write(pdf)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.replace(staged, target)
            finally:
                staged.unlink(missing_ok=True)
        return {"status": "exported", "revision_id": revision["revision_id"], "artifact_id": ref,
                "path": str(target), **record}
