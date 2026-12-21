# Vendored guest libraries (ADR-012 §6, ADR-002 §4)

Pure-Python packages bundled into the kernel wasm so guest programs can
parse HTML and PDF (`toMarkdown@v1`, ADR-031). Copied verbatim
from PyPI wheels; no local patches — re-vendor to upgrade.

| package | version | license | guest-importable |
|---|---|---|---|
| bs4 (beautifulsoup4) | 4.15.0 | MIT | yes |
| soupsieve | 4.1.6 | MIT | yes (bs4 dep) |
| markdownify | 1.2.4 | MIT | yes |
| pypdf | 7.4.2 | BSD-3-Clause | yes |
| typing_extensions | 4.16.0 | PSF-2.0 | no — bs4 internal |

Original upstream license and attribution files are retained in
[`licenses/`](licenses/). Exact wheel versions, URLs and hashes are
recorded in [`licenses/vendored-python.json`](../../licenses/vendored-python.json).
Keep these notices with the sources and with binary redistributions.

bs4 runs on the stdlib `html.parser` backend only (no lxml — C
extension). Guest-importable names are gated by `_ALLOWED` in app.py;
the internals resolve through the real import machinery once bundled.
