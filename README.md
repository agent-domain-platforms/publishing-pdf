# Fixed-layout A4 catalog PDF generation with Typst

Build and revise a one-page A4 product catalog PDF from two product records and their approved PNG images. Compose copy edits, image changes and whole-card swaps through a local JSON CLI and workspace.

agent-domain-publishing 0.1.0a4 is an experimental alpha. This source distribution is maintained from the [Agent Domain Platforms monorepo](https://github.com/agent-domain-platforms/agent-domain-platforms) and uses the same package and public release archives.

## Existing-tool integration example

[Typst native package and checked catalog PDF integration](https://agent-domain-platforms.github.io/agent-domain-platforms/integrations/typst-publishing/) provides runnable source, tested versions and explicit interoperability limits. [Example source](https://github.com/agent-domain-platforms/agent-domain-platforms/tree/main/integrations/typst-publishing) is maintained in the canonical repository separately from this unchanged release snapshot. This is a maintainer-authored integration, not an official upstream extension or endorsement.

## Supported inputs

- Version 1 product JSON with SKU-A followed by SKU-B
- Registered single-frame 700 × 300 RGB PNGs, up to 8 MiB per file, with safe lowercase filenames and approval for their respective SKUs

## Compose operations

- Update approved copy and its image binding, validate the candidate PDF, then commit and export.
- Swap two product cards, check glyph bounds and apply approved shorter copy after an overflow diagnostic.

The [CLI reference and worked examples](packages/publishing/README.md) show how to pass state, validation, artifact and operation references between commands. The [capability contract](packages/publishing/src/agent_domain_publishing/capability.json) defines the exact request and response fields. The [platform overview](https://github.com/agent-domain-platforms/agent-domain-platforms/blob/eee8986010183f4d560b5c9d9a46ac2b2a05fad7/docs/platforms/publishing.md) describes release verification.

### Profile limits

- An existing PDF, InDesign file, or arbitrary layout is the editable source
- The task needs additional cards, flowing tables, page reflow, or template edits
- A replacement image has the wrong format or lacks approval for its SKU
- The deliverable requires print certification

## Install a verified release

Set up Typst 0.15.1 and the pinned Noto Sans KR font as documented in the package README.

Download the wheel or npm archive and compare its SHA-256 against the [published checksums](https://github.com/agent-domain-platforms/agent-domain-platforms/releases/download/v0.1.0-alpha.4/SHA256SUMS) and [release manifest](https://github.com/agent-domain-platforms/agent-domain-platforms/releases/download/v0.1.0-alpha.4/release-manifest.json). Run these commands in an activated virtual environment. Adjust the archive path to match its download location.

```sh
python -m pip install ./agent_domain_publishing-0.1.0a4-py3-none-any.whl
adp-publishing capabilities
```

| Archive | SHA-256 |
| --- | --- |
| [agent_domain_publishing-0.1.0a4-py3-none-any.whl](https://github.com/agent-domain-platforms/agent-domain-platforms/releases/download/v0.1.0-alpha.4/agent_domain_publishing-0.1.0a4-py3-none-any.whl) | `d7c2acc04df9cc1d4d6507adbdfc15a69837a2bfc221efa2f51d9a74b23cb517` |
| [agent_domain_publishing-0.1.0a4.tar.gz](https://github.com/agent-domain-platforms/agent-domain-platforms/releases/download/v0.1.0-alpha.4/agent_domain_publishing-0.1.0a4.tar.gz) | `5e454355bc208ea53f10e1f1a4dbc688dc2bee569ad3eda8b5449e5d4572f5cd` |

[Canonical release](https://github.com/agent-domain-platforms/agent-domain-platforms/releases/tag/v0.1.0-alpha.4)

## Test this checkout

Set up Typst 0.15.1 and the pinned Noto Sans KR font as documented in the package README.

```sh
cd packages/publishing
python -m pip install .
python -m unittest discover -s tests -v
```

See the [package README](packages/publishing/README.md) for setup, the [domain index](capabilities.json) for machine-readable release information, and the [optional Skill](skills/pdf-product-cards/SKILL.md) for agent guidance.

## Source and contributions

The checked-in package source, tests and fixtures come from the tagged monorepo release. Contribute changes to the [canonical monorepo](https://github.com/agent-domain-platforms/agent-domain-platforms/blob/main/CONTRIBUTING.md) under packages/publishing. The [source manifest](source-manifest.json) records source commits and file digests. To regenerate, use the recorded version of the [generator](https://github.com/agent-domain-platforms/agent-domain-platforms/blob/main/tools/build_domain_distributions.py) in a canonical checkout with the referenced tags and run the following from its root. Replace new-output-directory with a path that does not exist.

```sh
python tools/build_domain_distributions.py --domain publishing --output new-output-directory
```

The generated checkout is under publishing-pdf in the output directory. Generation uses local Git objects.

[Apache-2.0 license](LICENSE) · [Package third-party notices](packages/publishing/THIRD_PARTY_NOTICES.md)
