# Insert a catalog row and check page movement

Inserting one row at the front takes the synthetic A4 catalog from 11 rows on one page to 12 rows on two pages, moves `SKU-011` to page 2, and repeats all four column headers.

Run the example from the central repository root with Python 3.12, the installed `adp-publishing` CLI matching `packages/publishing`, and a fresh output directory:

```sh
python tools/try_workflow.py publishing --out trial-publishing
```

The launcher needs Typst CLI 0.15.1 on PATH or at `ADP_TYPST`. Set `ADP_FONT_DIR` to a dedicated directory containing the pinned Noto Sans KR font from the [publishing installation guide](../../../packages/publishing/README.md#install-locally).

The runner uses the bundled synthetic table and writes `before.pdf` and `after.pdf` under the output directory. Its temporary CLI workspace is removed when the run ends. It checks the committed row order and page map, the actual PDF page tree and SHA-256, and the header and cell evidence tied to the passing PDF. A successful run prints one JSON object. An existing output directory is rejected.

This example covers the fixed four-column A4 table profile. It needs no user documents or network access after setup. Variable-height rows, arbitrary PDF editing and print certification are outside its scope.
