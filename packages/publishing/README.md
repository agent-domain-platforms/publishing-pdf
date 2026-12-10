# Agent Domain Publishing

An open-source local publishing core that lets external agents compose operations on shared source records, documents, assets, layouts, and editions. Python package version **0.1.0a4** supports the two-card A4 profile `fixed-card-a4@2`. This version corrects glyph overhang in the earlier alpha 3 output, checks all four text-field edges using PDF glyph geometry, and requires the current validation policy for new commits.

## Platform and supported profile

| Layer | Available in this alpha | Planned extension |
|---|---|---|
| Source and document | Two stable record IDs, structured fields, approved PNG bindings, JSON import | Source adapters, richer record/block models |
| Layout and checks | Two fixed Typst slots with editable assignment, field measurements, PDF glyph bounds, image placement and source pixels | Flowing tables, image folios, additional profile-specific rules |
| State and output | Immutable candidates, candidate-bound validation, revisions, receipts, PDF exports | Additional output formats and explicit conversion-loss reports |

The CLI exposes individual operations. An agent can inspect a candidate, change one field, reuse its candidate reference in another edit, validate it, and decide whether to commit. The public JSON contract is available through `adp-publishing capabilities` and the [repository capability card](src/agent_domain_publishing/capability.json). SDK and MCP adapters are planned access paths for the same core.

## Install locally

1. Install Python 3.11 or later and [Typst CLI 0.15.1](https://github.com/typst/typst/releases/tag/v0.15.1). Put Typst on PATH or set `ADP_TYPST` to its executable.
2. Place the pinned [Noto Sans KR TTF](https://raw.githubusercontent.com/google/fonts/b38c5c93af322c45f633e17ac440ec1e6c94d489/ofl/notosanskr/NotoSansKR%5Bwght%5D.ttf) in a dedicated directory as `NotoSansKR.ttf` and set `ADP_FONT_DIR` to that directory. The file SHA-256 is `194018e6b2b293a7964f037b25c0249ce1418bc9ab3c971060a03aa57861e252`. The renderer excludes system fonts.
3. Find the publishing wheel or source archive on the [v0.1.0-alpha.4 release page](https://github.com/agent-domain-platforms/agent-domain-platforms/releases/tag/v0.1.0-alpha.4). Check the archive filename and SHA-256 against the external `release-manifest.json` and `SHA256SUMS` on that page.
4. Create a virtual environment and install the verified archive. Use the path where you saved the download.

```text
python -m venv .venv
# Activate .venv for your shell, then:
python -m pip install ./agent_domain_publishing-0.1.0a4-py3-none-any.whl
adp-publishing --version
adp-publishing capabilities
adp-publishing --state demo init --example
adp-publishing --state demo inspect
```

For example, set the runtime location in PowerShell with `$env:ADP_TYPST = 'C:\tools\typst.exe'` and `$env:ADP_FONT_DIR = 'C:\tools\adp-fonts'`, replaced with paths on your machine. On POSIX shells, export the same environment variables.

To install from the source archive, pass `./agent_domain_publishing-0.1.0a4.tar.gz` to `pip install` instead. From a checkout, run `python -m pip install .` in this package directory. The core runs offline once dependencies are available and needs no browser, model key, service account, or network endpoint.

## Compose the JSON commands

Use UTF-8 JSON files with `adp-publishing --state demo COMMAND --request request.json`, or use `--request -` for stdin. Bare `inspect` reads the current head. To inspect a candidate over stdin, pass `--request -` explicitly with a `candidate_id` payload. Each command returns one JSON response. A completed `validate` command has `passed: false` when the candidate fails. Command errors return `ok: false`, an error code, and exit status 1.

| Command | Input fields beyond `operation_id` | Result |
|---|---|---|
| `inspect` | Optional `candidate_id` or `revision_id`. No operation ID needed. | Selected data, current head, typed edit reference, approved assets and `slot_assignments` |
| `patch` | `base_revision_id` or `base_candidate_id`, plus `changes: [{sku, field, value}]` | New candidate ID, SHA-256 and typed edit reference, with placement retained |
| `swap-slots` | `base_revision_id` or `base_candidate_id`, plus `slot_ids: ["card-A", "card-B"]` | New candidate ID, SHA-256, typed edit reference and exchanged placement |
| `validate` | `candidate_id` | Validation ID and policy, candidate SHA-256, placement, pass/fail, diagnostics and the checked artifact reference on pass |
| `commit` | `candidate_id`, `validation_id` | Revision ID, revision number, typed edit reference and artifact ID |
| `export` | `revision_id` | PDF path in `exports/`, artifact ID and SHA-256 |
| `status` | `operation_id` only | Original operation receipt |

For example, write this to `patch.json`, replacing `<head>` with the revision ID returned by `inspect`, and run `adp-publishing --state demo patch --request patch.json`.

```json
{"operation_id":"change-spec","base_revision_id":"<head>","changes":[{"sku":"SKU-A","field":"spec","value":"300 ml"}]}
```

Use the returned ID in the next request, e.g. `{"operation_id":"check-spec","candidate_id":"<candidate>"}` with `validate`.

For another edit, use the returned `reference.request_field` as the request key and `reference.id` as its value. A committed revision can still include its originating `candidate_id` for lineage. To edit that revision, use its `base_revision_id` reference. If another branch has already committed, inspect the new head and apply just the intended edits there, then obtain fresh validation before committing.

Within this profile, `card-A` is the left slot and `card-B` the right slot. Each holds one SKU. Use the previous candidate's ID to compose a swap with field edits.

```json
{"operation_id":"exchange-placement","base_candidate_id":"<candidate>","slot_ids":["card-A","card-B"]}
```

A swap changes the candidate hash and keeps its product-data hash. It moves the complete cards, including their approved images. The product order in source JSON and each SKU's asset approvals stay the same. An invalid slot pair returns `INVALID_SLOT_PAIR`. A validation from before the swap returns `VALIDATION_STALE` if supplied for the new candidate.

For custom input, call `init` with `operation_id`, `data`, `assets`, and `approved_assets`. Use `data: {"schema_version":1,"products":[... ]}` in SKU-A, SKU-B order. Each object has `sku`, `name`, `price`, `spec`, `description`, and `image`. Price is an ASCII digit string. Image IDs are lowercase PNG basenames. Map image IDs to `{"base64":"...","sha256":"..."}` in `assets`. Map each SKU to a list of approved image IDs in `approved_assets`. Each used image must be RGB PNG, 700×300. The input assets and their approval list become part of the workspace. Approvals are fixed at initialization in this profile.

The capability card enumerates the custom input shape and limits. An `UNSUPPORTED_DOCUMENT` diagnostic provides a JSON Pointer relative to `init.data` and lists missing or unknown keys where relevant. For example, `/products/0` with `missing: ["spec"]` points to the first record. A non-object `data` returns `INVALID_DOCUMENT`. A non-string field such as a numeric `spec` is reported by the field validator using its SKU and field name.

**Workflow 1 · Correct an overflowing field.** Read the head, patch SKU-A's `spec` to an overlong value, and validate that candidate. The response identifies the overflowing field. A commit using that evidence fails. Patch an approved replacement value from the original head or candidate, validate the new ID, commit with its new validation ID, then export the committed revision.

**Workflow 2 · Reorder edits and recover a receipt.** Start two fresh example workspaces. In one, set SKU-A's `image` to `sku-a-alt.png` and then change `description`. In the other, reverse the order. Each second patch receives the preceding candidate ID. Inspect and validate the intermediate candidate, then validate the final one. Using the intermediate validation ID with the final candidate gives `VALIDATION_STALE`. Send the final commit, discard its response, then run the same request again or query `status`. The PDF and final data should agree in both workspaces, with one committed revision in each.

**Workflow 3 · Compose placement and content edits.** A caller can edit a SKU, exchange the two slots, then apply a correction to that candidate. A text overflow diagnostic identifies its `sku`, `field` and `slot_id`. Use a new operation ID for the corrected candidate. The [public task fixture](examples/slot-swap-task.json) provides authorized values and outcome criteria for a consumer to choose its own command sequence.

Revision, artifact, and operation receipts are persisted together in a local SQLite database. A repeated operation ID with identical JSON returns the stored receipt. Using the ID for a different command or payload returns `OPERATION_ID_CONFLICT`. A recorded command error marks `correction_requires_new_operation_id`. Use a new operation ID when correcting that request or a failed validation. If example initialization failed because a dependency was missing, fix the dependency and send `{"operation_id":"init-corrected","example":true}` to `init`.

After a response is lost, query `status` with the same workspace and operation ID. If `status` returns `NOT_INITIALIZED` after the first `init`, there is no database at the supplied workspace path. Check the path and repeat the exact original `init` and operation ID in that workspace. If it returns `OPERATION_UNKNOWN`, the database exists and has no completed receipt for that ID. Repeat the original command, payload and ID if they are known. An export is a derived file and can be regenerated with a new operation ID if it was deleted. The database retains the authoritative PDF bytes.

The `fixed-card-ink@1` policy checks conservative glyph bounds against all four edges of each field. A new commit made with earlier validation returns `VALIDATION_STALE`. Run `validate` on that candidate using a new operation ID, then submit a new commit with the returned validation ID and another new operation ID. Saved receipts replay as recorded and committed PDFs retain their original bytes. For an older receipt without a typed edit reference, use `inspect` to retrieve the current reference.

## Build and verify

```text
python -m pip install build
python -m build
# In a fresh virtual environment, install the built wheel:
python -m pip install dist/agent_domain_publishing-0.1.0a4-py3-none-any.whl
python -m unittest discover -s tests -v
```

The tests launch CLI processes and independently examine PDF text, slot placement and image pixels. They also check stale evidence, state preservation after rejection, and receipt replay. Plain field edits protect the other card's position. A swap preserves its contents at its new position. This profile supports exactly two fixed slots. Table reflow and folio are planned. Arbitrary Typst input, PDF reverse editing, INDD/IDML exchange, PDF/X, physical printing, network filesystems and power-loss behavior are outside the verified scope. A bounded discovery trial is documented. General agent selection, reuse and adoption rates remain unverified. [Release notes](release-notes.md) · [Trial record](https://github.com/agent-domain-platforms/agent-domain-platforms/blob/fcb75124d7496d7d1638e0e58c2956fd9b5d3f45/docs/agent-discovery-2026-12-10.json) · [Third-party notices](THIRD_PARTY_NOTICES.md)
