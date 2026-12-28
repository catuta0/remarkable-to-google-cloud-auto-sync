"""Read one .rm page on stdin, write a one-page PDF on stdout, using the vendored
Scrybble rmc/rmscene fork (with the long-word wrapping fix)."""
import io
import logging
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE / "vendor"), str(HERE / "vendor" / "stub")]
logging.disable(logging.WARNING)

import pymupdf  # noqa: E402
from rmscene import read_tree  # noqa: E402
from rmc.exporters.svg.rendering import tree_to_svg  # noqa: E402

tree = read_tree(io.BytesIO(sys.stdin.buffer.read()))
buf = io.StringIO()
tree_to_svg(tree, buf)
svg = pymupdf.open(stream=buf.getvalue().encode(), filetype="svg")
sys.stdout.buffer.write(svg.convert_to_pdf())
