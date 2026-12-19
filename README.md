# Generate multipage product tables and fixed-layout A4 cards with Typst

Replace approved text and images in two fixed product cards. The card profile prints SKU-A and SKU-B and requires approved 700 × 300 RGB PNGs.

## Where did the last catalog row go?

One A4 page with 11 rows. SKU-011 starts page 2 with all four headings repeated. This example uses synthetic inputs.

[before.pdf](examples/verified/publishing/sample/before.pdf) · [after.pdf](examples/verified/publishing/sample/after.pdf) · [How to keep the image and card positions while fixing overflowing copy](https://github.com/agent-domain-platforms/agent-domain-platforms/tree/skills-v0.1.7/examples/decisions/publishing) · [Check results](examples/verified/publishing/sample/workflow-result.json) · [How it works](examples/verified/publishing/README.md)

Reflow a four-column A4 product table while tracking row IDs and page changes. Compare approved copy and layout alternatives within a render budget.

agent-domain-publishing 0.1.0a6 is an experimental alpha. This source distribution is maintained from the [Agent Domain Platforms monorepo](https://github.com/agent-domain-platforms/agent-domain-platforms) and uses the same package and public release archives.

[Input limits and commands](packages/publishing/README.md) · [Agent guide](skills/pdf-product-cards/SKILL.md) · [Machine-readable index](capabilities.json)

## Check your inputs

Use [first-check.json](first-check.json) to compare your files with this version's supported inputs.
The [online guide](https://agent-domain-platforms.github.io/agent-domain-platforms/tasks/publishing/#your-files) also links to the release and examples.
Before opening files, run the version check in the JSON guide. Stop if
`/version` is missing or differs from
`0.1.0a6`.

For a local trial, start with these synthetic source files. Source digests in the JSON guide cover the
originals. Use fresh copies and review all conditions before running each command.

- [src/agent_domain_publishing/resources/table-example.json](packages/publishing/src/agent_domain_publishing/resources/table-example.json) → catalog-table.request.json. Create a new UTF-8 JSON object with operation_id set to preview-1 and profile set to catalog-table-a4@1. Put the entire fixture object under data to preserve schema_version 1, row order and the digit strings in price.

## Check the example offline

Use Python 3.12 at the root of this checkout. These commands show requirements and compare the bundled files with the saved receipt. They need no package installation.

```sh
python tools/try_workflow.py publishing --plan
python tools/try_workflow.py publishing --verify examples/verified/publishing/sample
```

### Repeat the workflow with the release archive

Install Typst 0.15.1 on PATH and set ADP_FONT_DIR as described in the package guide. Use a fresh output directory. The run downloads and checks the archive, installs dependencies temporarily and writes local files. It uploads nothing.

```sh
python tools/try_workflow.py publishing --out trial-publishing
python tools/try_workflow.py publishing --verify trial-publishing
python tools/try_workflow.py publishing --summary trial-publishing
```

The summary checks the bundled run locally. It leaves out personal paths and file contents. You can [report an outcome or a blocker](https://github.com/agent-domain-platforms/agent-domain-platforms/issues/new?template=workflow.yml). Reports are public. Omit private files, paths and personal details. Agents need user permission to post.

## Existing-tool integration example

[Typst native package and checked catalog PDF integration](https://agent-domain-platforms.github.io/agent-domain-platforms/integrations/typst-publishing/) provides runnable source, tested versions and explicit interoperability limits. The maintainers publish the [example source](https://github.com/agent-domain-platforms/agent-domain-platforms/tree/main/integrations/typst-publishing) separately from this release snapshot.

## Supported inputs

- Fixed card workflow with version 1 product JSON and SKU-A followed by SKU-B
- Registered single-frame 700 × 300 RGB PNGs, up to 8 MiB per file, with safe lowercase filenames and approval for their respective SKUs
- Structured product rows in the fixed four-column A4 profile or approved card alternatives

## Compose operations

- Plan cell edits from two CSV price lists with matching row IDs and order.
- Experimental. Move a row and inspect the resulting page breaks in a four-column PDF.
- Reflow a four-column A4 product table while tracking row IDs and page changes.
- Experimental — Compare approved copy and layout alternatives within a render budget.
- Update approved copy and its image binding, validate the candidate PDF, then commit and export.
- Swap two product cards, check glyph bounds and apply approved shorter copy after an overflow diagnostic.

The [CLI reference and worked examples](packages/publishing/README.md) show how to pass state, validation, artifact and operation references between commands. The [capability contract](packages/publishing/src/agent_domain_publishing/capability.json) defines the exact request and response fields. The [platform overview](https://github.com/agent-domain-platforms/agent-domain-platforms/blob/97a2e0eb0d74e0ac1db9382f36e0e327d1e75ee8/docs/platforms/publishing.md) describes release verification.

### Choose another workflow in these cases

- An existing PDF, InDesign file, or arbitrary layout is the editable source
- Arbitrary flowing text, custom templates or extra cards in the fixed two-card layout
- A replacement image has the wrong format or lacks approval for its SKU
- The deliverable requires print certification

## Install a verified release

Set up Typst 0.15.1 and the pinned Noto Sans KR font as documented in the package README.

Download the Python wheel listed below. Check its SHA-256 against the [published checksums](https://github.com/agent-domain-platforms/agent-domain-platforms/releases/download/v0.1.0-alpha.10/SHA256SUMS) and [release manifest](https://github.com/agent-domain-platforms/agent-domain-platforms/releases/download/v0.1.0-alpha.10/release-manifest.json). Run these commands in an activated virtual environment. Adjust the archive path to match its download location.

```sh
python -m pip install ./agent_domain_publishing-0.1.0a6-py3-none-any.whl
adp-publishing capabilities
```

| Archive | SHA-256 |
| --- | --- |
| [agent_domain_publishing-0.1.0a6-py3-none-any.whl](https://github.com/agent-domain-platforms/agent-domain-platforms/releases/download/v0.1.0-alpha.10/agent_domain_publishing-0.1.0a6-py3-none-any.whl) | `e3510e7b6855a6f654daa840198f0db3f0b84edc6b650d73f5f73506079a0246` |
| [agent_domain_publishing-0.1.0a6.tar.gz](https://github.com/agent-domain-platforms/agent-domain-platforms/releases/download/v0.1.0-alpha.10/agent_domain_publishing-0.1.0a6.tar.gz) | `7f27b784d97b9f5fb86d8be9bfacf4ac4badd564df49928ec6b4bf76d333dc6a` |

[Canonical release](https://github.com/agent-domain-platforms/agent-domain-platforms/releases/tag/v0.1.0-alpha.10)

## Test this checkout

Set up Typst 0.15.1 and the pinned Noto Sans KR font as documented in the package README. Start at the root of the checkout.

```sh
cd packages/publishing
python -m pip install . pytest
python -m pytest -q
```

See the [package README](packages/publishing/README.md) for setup and the [domain index](capabilities.json) for machine-readable release information.

## Source and contributions

Package code, capability data, tests and fixtures come from the tagged release. The [reviewed setup guide](https://github.com/agent-domain-platforms/agent-domain-platforms/blob/19b845fbe2f8b7c17875456193a65ed743322352/packages/publishing/README.md) may contain later documentation fixes. Contribute changes to the [canonical monorepo](https://github.com/agent-domain-platforms/agent-domain-platforms/blob/main/CONTRIBUTING.md) under packages/publishing. The [source manifest](source-manifest.json) records source commits and file digests. To regenerate, use the recorded version of the [generator](https://github.com/agent-domain-platforms/agent-domain-platforms/blob/main/tools/build_domain_distributions.py) in a canonical checkout with the referenced tags and run the following from its root. Replace new-output-directory with a path that does not exist.

```sh
python tools/build_domain_distributions.py --domain publishing --output new-output-directory
```

The generated checkout is under publishing-pdf in the output directory. Generation uses local Git objects.

[Apache-2.0 license](LICENSE) · [Package third-party notices](packages/publishing/THIRD_PARTY_NOTICES.md)
