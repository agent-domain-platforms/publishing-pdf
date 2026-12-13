"""Bounded comparison of explicitly approved descriptions and card placements.

Comparisons persist their approved inputs, base identity and probe results only.
They do not create candidates, validation records or PDF artifacts. Selection
materializes one passed choice as an ordinary unvalidated candidate. A caller
must still use the normal validate/commit workflow before publishing it.

Engine.run owns the transaction and operation receipt around these handlers.
An identical request is replayed there without running its probes again.
"""

from __future__ import annotations

import copy

from .store import request_hash, sha256


COMPARISON_POLICY = "approved-card-alternatives@1"
MAX_DESCRIPTIONS = 2
MAX_PLACEMENTS = 2
MAX_BUDGET = 4
PLACEMENTS = ("keep", "swap")


def _approved_inputs(request):
    from .engine import DomainError, SKUS, shape

    sku = request["sku"]
    if not isinstance(sku, str) or sku not in SKUS:
        raise DomainError("INVALID_COMPARISON", "Choose a supported SKU.",
                          field="sku", allowed_skus=sorted(SKUS))
    descriptions = request["descriptions"]
    if not isinstance(descriptions, list) or not 1 <= len(descriptions) <= MAX_DESCRIPTIONS:
        raise DomainError("INVALID_COMPARISON", "Supply one or two approved descriptions.",
                          field="descriptions", expected="1..2 objects with id and text")
    seen = set()
    for index, description in enumerate(descriptions):
        shape(description, ("id", "text"))
        identifier = description["id"]
        if (not isinstance(identifier, str) or not identifier.strip()
                or len(identifier) > 96 or identifier in seen):
            raise DomainError("INVALID_COMPARISON", "Description IDs must be unique nonempty strings.",
                              field=f"descriptions/{index}/id", expected="unique string of 1..96 characters")
        if not isinstance(description["text"], str) or len(description["text"]) > 4096:
            raise DomainError("INVALID_COMPARISON", "Approved description text must be a string.",
                              field=f"descriptions/{index}/text", expected="at most 4096 characters")
        seen.add(identifier)
    placements = request["placements"]
    if (not isinstance(placements, list) or not 1 <= len(placements) <= MAX_PLACEMENTS
            or not all(isinstance(value, str) and value in PLACEMENTS for value in placements)
            or len(set(placements)) != len(placements)):
        raise DomainError("INVALID_COMPARISON", "Choose keep and/or swap once each.",
                          field="placements", allowed_placements=list(PLACEMENTS))
    budget = request["budget"]
    if type(budget) is not int or not 1 <= budget <= MAX_BUDGET:
        raise DomainError("INVALID_COMPARISON", "Budget must be an integer from one to four.",
                          field="budget", expected="integer 1..4; booleans are not accepted")
    return sku, copy.deepcopy(descriptions), list(placements), budget


def _card_base(engine, request):
    from .engine import DomainError, LEGACY_PROFILE, PROFILE

    parent, parent_id, base = engine.edit_base(request)
    if parent.get("profile") not in (PROFILE, LEGACY_PROFILE):
        raise DomainError(
            "UNSUPPORTED_PROFILE",
            "Layout alternatives support fixed cards only; use edit-row and validate for catalog-table-a4@1.",
            observed_profile=parent.get("profile"), supported_profiles=[PROFILE, LEGACY_PROFILE],
            next_action="use_table_edit_row_and_validate",
        )
    return parent, parent_id, base


def _variant(parent, sku, description, placement):
    from .engine import effective_slots

    data = copy.deepcopy(parent["data"])
    for product in data["products"]:
        if product["sku"] == sku:
            product["description"] = description
    mapping = effective_slots(parent)
    if placement == "swap":
        mapping["card-A"], mapping["card-B"] = mapping["card-B"], mapping["card-A"]
    return data, mapping


def compare_layouts(engine, request):
    """Probe at most four approved alternatives in caller-specified order."""
    from .engine import DomainError, PROFILE, VALIDATION_POLICY, shape

    shape(request, ("operation_id", "sku", "descriptions", "placements", "budget"),
          ("base_revision_id", "base_candidate_id"))
    sku, descriptions, placements, budget = _approved_inputs(request)
    parent, parent_id, base = _card_base(engine, request)
    registry = engine.store.get("meta", "assets")
    registry_digest = request_hash(registry)
    if parent["asset_registry_sha256"] != registry_digest:
        raise DomainError("COMPARISON_STALE", "The base asset registry no longer matches.",
                          next_action="inspect_current_head_and_compare_again")
    base_request = {key: request[key] for key in ("base_revision_id", "base_candidate_id") if key in request}
    trials = []
    for description in descriptions:
        for placement in placements:
            data, mapping = _variant(parent, sku, description["text"], placement)
            trial = {"id": f"trial-{len(trials) + 1}", "description_id": description["id"],
                     "placement": placement, "slot_assignments": mapping,
                     "data_sha256": request_hash(data), "status": "unexecuted"}
            if len(trials) >= budget:
                trial["reason"] = "budget_exhausted"
            else:
                # check() returns transient bytes/metrics; never save_artifact,
                # save_candidate or validate here. No probe authorizes a commit.
                pdf, diagnostics, metrics = engine.check(data, registry, mapping)
                trial["status"] = "passed" if not diagnostics and pdf is not None else "rejected"
                trial["diagnostics"] = copy.deepcopy(diagnostics)
                if pdf is None and not diagnostics:
                    trial["diagnostics"] = [{"code": "PROBE_OUTPUT_MISSING",
                                              "next_action": "compare_again_after_resolving_renderer_failure"}]
                if trial["status"] == "passed":
                    trial["pdf_sha256"] = sha256(pdf)
                    trial["evidence_sha256"] = request_hash({
                        "data_sha256": trial["data_sha256"], "slot_assignments": mapping,
                        "validation_policy": VALIDATION_POLICY, "pdf_sha256": trial["pdf_sha256"],
                        "metrics_sha256": request_hash(metrics),
                    })
            trials.append(trial)
    counts = {"total": len(trials), "executed": min(budget, len(trials))}
    counts.update({status: sum(trial["status"] == status for trial in trials)
                   for status in ("passed", "rejected", "unexecuted")})
    record = {
        "schema_version": 1, "comparison_policy": COMPARISON_POLICY,
        "profile": PROFILE, "validation_policy": VALIDATION_POLICY,
        "base_request": base_request, "parent_id": parent_id, "base_revision_id": base,
        "parent_sha256": request_hash(parent), "asset_registry_sha256": registry_digest,
        "sku": sku, "descriptions": descriptions, "placements": placements,
        "budget": budget, "trials": trials, "counts": counts,
    }
    checksum = request_hash(record)
    comparison_id = "cmp-" + checksum
    record.update(comparison_id=comparison_id, comparison_sha256=checksum)
    engine.store.put("comparison", comparison_id, record)
    return {
        "comparison_id": comparison_id, "comparison_sha256": checksum,
        "base_revision_id": base, "parent_id": parent_id, "sku": sku,
        "budget": budget, "counts": counts, "trials": trials,
        "reference": {"kind": "comparison", "id": comparison_id, "request_field": "comparison_id"},
        "required_action": "select-layout" if counts["passed"] else "compare-layouts",
        "publication_effect": "none",
    }


def select_layout(engine, request):
    """Materialize one passed approved choice; validation is still required."""
    from .engine import DomainError, identifier, shape

    shape(request, ("operation_id", "comparison_id", "trial_id"))
    comparison = engine.fetch("comparison", request["comparison_id"])
    trial_id = identifier(request["trial_id"], "trial_id")
    if comparison.get("comparison_policy") != COMPARISON_POLICY:
        raise DomainError("COMPARISON_STALE", "Create a comparison under the current comparison contract.",
                          next_action="inspect_current_head_and_compare_again")
    matches = [trial for trial in comparison["trials"] if trial["id"] == trial_id]
    if not matches:
        raise DomainError("TRIAL_UNKNOWN", "Choose a trial from this comparison.", trial_id=trial_id,
                          allowed_trial_ids=[trial["id"] for trial in comparison["trials"]])
    trial = matches[0]
    if trial["status"] != "passed":
        raise DomainError("TRIAL_NOT_PASSED", "Only an executed, passed trial can become a candidate.",
                          trial_id=trial_id, status=trial["status"],
                          allowed_trial_ids=[item["id"] for item in comparison["trials"] if item["status"] == "passed"],
                          next_action="select_passed_trial_or_compare_again")
    parent, parent_id, base = _card_base(engine, comparison["base_request"])
    registry = engine.store.get("meta", "assets")
    if (parent_id != comparison["parent_id"] or base != comparison["base_revision_id"]
            or request_hash(parent) != comparison["parent_sha256"]
            or request_hash(registry) != comparison["asset_registry_sha256"]):
        raise DomainError("COMPARISON_STALE", "The comparison no longer matches its base or approved assets.",
                          next_action="inspect_current_head_and_compare_again")
    approved = next(item for item in comparison["descriptions"] if item["id"] == trial["description_id"])
    data, mapping = _variant(parent, comparison["sku"], approved["text"], trial["placement"])
    if request_hash(data) != trial["data_sha256"] or mapping != trial["slot_assignments"]:
        raise DomainError("COMPARISON_STALE", "The selected trial does not match its approved inputs.",
                          next_action="inspect_current_head_and_compare_again")
    candidate = engine.save_candidate(data, mapping, parent_id, base)
    return {**candidate, "comparison_id": comparison["comparison_id"], "trial_id": trial_id,
            "required_action": "validate"}
