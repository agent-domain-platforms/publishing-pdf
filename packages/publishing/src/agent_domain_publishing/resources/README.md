# Fixed-card resources

The original synthetic artwork and fixture prose are CC0-1.0. The template is
adapted from the original experiment's CC0 template. Release Python code is
Apache-2.0. No customer data, third-party artwork, Typst executable, or font binary
is included here.

`example.json` has exactly two product objects, in the order SKU-A then SKU-B.
Their image values are filenames, resolved only from the supplied asset mapping.
`asset_contract.json` records the example's per-SKU approval map. The store, not
the renderer, enforces document-specific approved IDs and source hashes; users
can explicitly register their own assets. The renderer accepts only single-frame
700x300 RGB PNG assets, at most 8 MiB per file, with safe lowercase filenames.

The physical output is one A4 page. Field rectangles, fonts, prefixes, and origin
coordinates are fixed in `layout_contract.json`. Text is literal (not Typst
markup), LF is explicit, and no clipping, abbreviation, or font shrinking is
applied. Other Unicode control/format characters are unsupported. Price is an
unsigned ASCII integer KRW string. Source SKU values and product order stay fixed.
Field measurement and placement use the same ascender and descender settings.
The validator checks the four edges of conservative PDFium glyph boxes against
the field rectangle with 0.005 pt for numeric rounding.

The `fixed-card-a4@2` renderer accepts an optional keyword-only `slot_assignments`
mapping. It must contain exactly `card-A` and `card-B`, assigned once each to
`SKU-A` and `SKU-B`. Omitting it preserves the v1 default assignment recorded by
`placements[].sku`. Swapping assignments moves the entire product, including its
SKU-bound approved image, between the two fixed rectangles. Arbitrary coordinates,
partial assignments, and repeated products are unsupported. Source `data.json`
is preserved; the private `render.json` adapter adds validated effective `slots`
without mutating caller data. The template also accepts plain v1 data using the
default placement. Direct template compilation alone is never validation.

Runtime requirements are Typst **0.15.1** and a dedicated `ADP_FONT_DIR` containing
only the pinned **Noto Sans KR** variable TrueType font (the filename may vary).
System and embedded font discovery are disabled; extra font files are rejected.
The font is SIL OFL-1.1 and must be installed separately, retaining its license.

- Font commit: `b38c5c93af322c45f633e17ac440ec1e6c94d489`
- Font URL: https://raw.githubusercontent.com/google/fonts/b38c5c93af322c45f633e17ac440ec1e6c94d489/ofl/notosanskr/NotoSansKR%5Bwght%5D.ttf
- Font SHA256: `194018e6b2b293a7964f037b25c0249ce1418bc9ab3c971060a03aa57861e252`
- Font license: https://github.com/google/fonts/blob/b38c5c93af322c45f633e17ac440ec1e6c94d489/ofl/notosanskr/OFL.txt
- Typst releases: https://github.com/typst/typst/releases/tag/v0.15.1

`ADP_TYPST` is an executable path, never a shell command. If unset, `typst` is
resolved on PATH. Each render requires a fresh or empty isolated work directory.
Its evidence records the compiler and PDFium versions, pinned font hash, template/layout
hashes, the complete slot assignment and its hash, measurements, source pixels,
and actual PDF glyph/image inspection. Geometry evidence includes both `slot_id`
and `sku`; expected bounds come from the effective slot assignment.
Compiled invalid candidates may be returned for review; any diagnostic blocks
commit. This profile does not certify arbitrary templates or print standards.
