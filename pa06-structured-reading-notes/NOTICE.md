# NOTICE — provenance and licence

- **No third-party code is bundled.** The package is standard library only. PyMuPDF,
  pdfplumber and pypdf are optional run-time probes for PDFs; none is imported at
  module level.
- `noteskit/reader.py` is a compact reader written for this package. Its locator
  scheme (`p<page>:b<block>`) and heading heuristics follow the same author's earlier
  prototype for the sibling PDF-parsing task of this contest.
- `noteskit/minipdf.py` and `noteskit/model.py` are the author's own standard-library
  PDF reader from that earlier prototype, restored as the **last** backend in the
  chain (PyMuPDF -> pdfplumber -> pypdf -> minipdf) so that PDFs still work when no
  third-party library is importable. They are not third-party code.
- No paper, PDF, figure or table is included. `examples/example_paper.txt` is synthetic
  text written for this package; `examples/` contains no benchmark answer.
- Development testing used arXiv 1706.03762 and 1810.04805 locally; they are not
  redistributed here.
- Licence: MIT.
