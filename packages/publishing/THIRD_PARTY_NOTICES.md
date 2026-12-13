# Third-party materials and runtime dependencies

Release code is Apache-2.0. The field measurement and PDF geometry code are adaptations of the project's own local publishing proof of concept. Those prototype scripts had no separate public license grant. Their release versions are included here under the project's Apache-2.0 release license. The release uses SQLite transactions instead of distributing the previous file-based transaction implementation.

## Included synthetic material

The two sample records and the baseline geometric PNGs originated in the project's fixed-card publishing experiment and were marked CC0-1.0 there. The alternate cup PNG is an experiment-created color variant released under CC0-1.0. The Typst template adapts the original CC0-1.0 synthetic card template. No museum data, photos, third-party sample PDF, upstream binary, or font file is bundled. [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/).

The catalog-table template, synthetic example rows and workflow script are original project material released under Apache-2.0. The package uses the same external dependencies for both profiles.

## External dependencies

| Dependency | License | Use |
|---|---|---|
| [Typst CLI 0.15.1](https://github.com/typst/typst/tree/v0.15.1) | Apache-2.0 | User-installed local typesetter. The upstream distribution includes its notices. |
| [Noto Sans KR, pinned Google Fonts source](https://github.com/google/fonts/tree/b38c5c93af322c45f633e17ac440ec1e6c94d489/ofl/notosanskr) | OFL-1.1 | User-supplied font file. License is provided at the pinned source. |
| [pdfplumber](https://github.com/jsvine/pdfplumber) | MIT | PDF page and image geometry inspection. |
| [pypdfium2](https://github.com/pypdfium2-team/pypdfium2#licensing) | Apache-2.0 or BSD-3-Clause for bindings. See the installed wheel's notices for PDFium and its bundled dependencies. | PDF glyph geometry. Already installed transitively by pdfplumber and now declared directly. This package does not embed PDFium binaries. |
| [Pillow](https://github.com/python-pillow/Pillow) | MIT-CMU for [tested 13.0.0](https://pypi.org/project/Pillow/13.0.0/). See the installed distribution's LICENSE and metadata for other versions. | PNG decoding and independent pixel checks. |
| [pypdf](https://github.com/py-pdf/pypdf) | BSD-3-Clause | PDF image streams for runtime pixel checks and tests. |
| [SQLite](https://sqlite.org/copyright.html) | Public domain | Through the Python standard library. |

The Python packages and their transitive dependencies are installed separately and retain the licenses in their own distributions.
