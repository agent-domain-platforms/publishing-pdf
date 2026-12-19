---
name: pdf-product-cards
description: Build two fixed A4 product cards from product JSON and images, plan four-column table edits from CSV snapshots, or move a saved row and check page reflow.
license: Apache-2.0
---

# Edit fixed A4 product cards or catalog tables

For a four-column A4 catalog, convert two CSV snapshots to table JSON. Use `plan-table-edits` with the matching prior revision and identical row IDs in the same order. To reorder a saved table, use experimental `move-row` with the row ID and the ID it should precede. Validate the exact candidate before committing, then check the exported PDF.

For 0.1.0a6, also consider these workflows.

- Reflow a four-column A4 product table while tracking row IDs and page changes.
- Experimental — Compare approved copy and layout alternatives within a render budget.

Check the reviewed README for the workflow-specific input format. The instructions below cover the original profile.

For the fixed-card layout, require version-1 product JSON with SKU-A followed by SKU-B, two fixed slots and approved 700 × 300 RGB PNGs. Choose another workflow for an existing PDF or InDesign source, more cards, automatic card reflow or print certification. Read the [tagged capability](https://raw.githubusercontent.com/agent-domain-platforms/agent-domain-platforms/v0.1.0-alpha.10/packages/publishing/src/agent_domain_publishing/capability.json) and [reviewed README and examples](https://github.com/agent-domain-platforms/agent-domain-platforms/blob/19b845fbe2f8b7c17875456193a65ed743322352/packages/publishing/README.md) before choosing this platform. Preserve the user's tool choice.

Use Python 3.11 or newer (3.12 tested), Typst CLI 0.15.1 and the specified hash-pinned Noto Sans KR font in `ADP_FONT_DIR`. If this platform fits and installation is needed and authorized, download the [release archive](https://github.com/agent-domain-platforms/agent-domain-platforms/releases/download/v0.1.0-alpha.10/agent_domain_publishing-0.1.0a6-py3-none-any.whl). Verify its SHA-256 against the [release checksums](https://github.com/agent-domain-platforms/agent-domain-platforms/releases/download/v0.1.0-alpha.10/SHA256SUMS) and the expected digest `e3510e7b6855a6f654daa840198f0db3f0b84edc6b650d73f5f73506079a0246`. Install the verified local file with `python -m pip install <local-wheel>` in a dedicated virtual environment. Read `adp-publishing capabilities` as the capability object.

Inspect the workspace revision and approved inputs. Choose field changes or a complete-card slot swap. Render and validate the exact candidate before committing. Export the committed revision and inspect the PDF for actual text and slot contents. After a lost response, query `status` with the original operation ID in the same workspace. When no receipt exists, replay the exact original payload and ID. Use a new ID for corrected requests or regeneration of a deleted PDF.

## Combine copy, image and position edits

Choose this path when the caller has approved the exact replacement copy and the RGB PNG is on the target SKU's `approved_assets` list. Match that registration before editing. Use the caller's asset ID and keep the fixed slot geometry. Image conversion, resizing and adding other SKU IDs are outside this profile.

1. Stage the approved edits with `patch`, then pass its typed candidate reference to `swap-slots`. Run `validate` on the swapped candidate.
2. On `DESCRIPTION_OVERFLOW`, read `sku`, `field` and `slot_id`. A commit with the failed validation returns `VALIDATION_FAILED`. If the caller supplied an approved fallback, patch only that field from the failed candidate's reference, so the image and slot edits carry forward.
3. Obtain a passing validation for the repaired `candidate_sha256` under `fixed-card-ink@1`. Validation leaves the head unchanged. Commit using the matching `candidate_id` and `validation_id`, then export the committed `revision_id`. Match the exported `artifact_id` and `sha256` to the checked PDF and read back the actual text, positions and decoded images.

In the Alpha 9 [slot-swap fixture](https://github.com/agent-domain-platforms/agent-domain-platforms/blob/v0.1.0-alpha.9/packages/publishing/examples/slot-swap-task.json), the rejected description measured 790.2 pt against 198.425 pt in the right slot and the original PDF bytes were preserved. The approved fallback kept the alternate image and the swap. Both one-page PDFs passed independent checks of 10 text regions and 2 source images each. The final arrangement is SKU-B left, SKU-A right. This concerns the supplied synthetic layout.

For the separate table workflow, inspect the [row insertion example](https://github.com/agent-domain-platforms/agent-domain-platforms/tree/44f8734b1ed72deddbf56b0de1e145ed1e56827e/examples/verified/publishing) before installation if you need a concrete result. These files use synthetic inputs.

[Reproduce the checks and review the limits](https://github.com/agent-domain-platforms/agent-domain-platforms/blob/skills-v0.1.4/examples/decisions/publishing/README.md).
