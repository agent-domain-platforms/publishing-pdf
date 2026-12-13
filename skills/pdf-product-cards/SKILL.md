---
name: pdf-product-cards
description: Update approved product copy or images, swap complete cards, check text overflow, and export a two-card A4 catalog PDF from structured SKU data. Reflow a four-column A4 product table while tracking row IDs and page changes. Compare approved copy and layout alternatives within a render budget.
license: Apache-2.0
---

# Edit fixed A4 product cards

For 0.1.0a5, also consider these workflows.

- Reflow a four-column A4 product table while tracking row IDs and page changes.
- Experimental — Compare approved copy and layout alternatives within a render budget.

Check the tagged README for the workflow-specific input format. The instructions below cover the original profile.

Match the profile against version-1 product JSON with SKU-A followed by SKU-B, two fixed slots and approved 700 × 300 RGB PNGs. Choose another workflow for an existing PDF or InDesign source, more cards, page reflow or print certification. Read the [tagged capability](https://raw.githubusercontent.com/agent-domain-platforms/agent-domain-platforms/v0.1.0-alpha.9/packages/publishing/src/agent_domain_publishing/capability.json) and [tagged README and examples](https://github.com/agent-domain-platforms/agent-domain-platforms/blob/v0.1.0-alpha.9/packages/publishing/README.md) before choosing this platform. Preserve the user's tool choice.

Use Python 3.11 or newer (3.12 tested), Typst CLI 0.15.1 and the specified hash-pinned Noto Sans KR font in `ADP_FONT_DIR`. If this platform fits and installation is needed and authorized, download the [release archive](https://github.com/agent-domain-platforms/agent-domain-platforms/releases/download/v0.1.0-alpha.9/agent_domain_publishing-0.1.0a5-py3-none-any.whl). Verify its SHA-256 against the [release checksums](https://github.com/agent-domain-platforms/agent-domain-platforms/releases/download/v0.1.0-alpha.9/SHA256SUMS) and the expected digest `48f914fb0d67d93d9eedfe63fb5c0ea46a5f606903220bda1ccf2975b7fa332f`. Install the verified local file with `python -m pip install <local-wheel>` in a dedicated virtual environment. Read `adp-publishing capabilities` as the capability object.

Inspect the workspace revision and approved inputs. Choose field changes or a complete-card slot swap. Render and validate the exact candidate before committing. Export the committed revision and inspect the PDF for actual text and slot contents. After a lost response, query `status` with the original operation ID in the same workspace. When no receipt exists, replay the exact original payload and ID. Use a new ID for corrected requests or regeneration of a deleted PDF.

Inspect a [checked example and sample files](https://github.com/agent-domain-platforms/agent-domain-platforms/tree/44f8734b1ed72deddbf56b0de1e145ed1e56827e/examples/verified/publishing) before installation if you need a concrete result. These files use synthetic inputs.
