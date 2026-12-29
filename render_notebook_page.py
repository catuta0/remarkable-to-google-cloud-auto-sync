"""Read one .rm page on stdin, write a one-page PDF on stdout, using the vendored
Scrybble rmc/rmscene fork (with the long-word wrapping fix). With a file path as
argument, also write there the top of every stroke as {stroke id: y in PDF points}."""
import io
import json
import logging
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE / "vendor"), str(HERE / "vendor" / "stub")]
logging.disable(logging.WARNING)

from rmscene import read_tree, scene_items as si  # noqa: E402
from rmc.exporters.svg import rendering as R  # noqa: E402
from rmc.exporters.svg.rendering import tree_to_svg  # noqa: E402

_tops = {}
_offset = [0.0]
_orig_draw_group = R.draw_group


def _draw_group(item, output, anchor_pos, newline_offsets=None, text_pos_x=None,
                anchor_x_pos=None, anchor_soft_offset=None):
    """Same as rmc's draw_group, but records where each stroke ends up."""
    _, ay = R.get_anchor(item, anchor_pos, newline_offsets or {}, text_pos_x,
                         anchor_x_pos or {}, anchor_soft_offset or {})
    _offset.append(_offset[-1] + R.rmc_config.yy(ay))
    for cid, child in item.children.items():
        if isinstance(child, si.Line) and child.points:
            _tops[str(cid)] = _offset[-1] + R.rmc_config.yy(min(p.y for p in child.points))
    try:
        _orig_draw_group(item, output, anchor_pos, newline_offsets, text_pos_x,
                         anchor_x_pos, anchor_soft_offset)
    finally:
        _offset.pop()


R.draw_group = _draw_group


def render_svg(rm_bytes):
    """SVG text of the page and {stroke id: top y in PDF points}."""
    _tops.clear()
    buf = io.StringIO()
    tree_to_svg(read_tree(io.BytesIO(rm_bytes)), buf)
    svg = buf.getvalue()
    y0 = float(re.search(r'viewBox="([^"]+)"', svg).group(1).split()[1])
    return svg, {k: round(v - y0, 1) for k, v in _tops.items()}


if __name__ == "__main__":
    import pymupdf
    svg, tops = render_svg(sys.stdin.buffer.read())
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(json.dumps(tops))
    sys.stdout.buffer.write(pymupdf.open(stream=svg.encode(), filetype="svg").convert_to_pdf())
