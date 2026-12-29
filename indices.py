#!/usr/bin/env python3
"""Per-notebook topic indices, kept outside the rendered PDFs so re-renders never lose them.

indices/<pdf path>.json holds the entries (written by `indices.py add`):
  {"topics":   [{"title": T, "page": PAGE_ID, "stroke": STROKE_ID, "y": Y}],
   "external": [{..., "target": PDF_PATH, "label": NAME}]}
PAGE_ID is the reMarkable page id, STROKE_ID the first handwriting stroke of the topic
(so the label follows it when typed text above pushes it down) and Y the height in points
on that page as rendered without indices, used when there is no such stroke any more.
After every render, apply() cuts each page at the blank horizontal line closest above
the topic, inserts a strip with a "[[title]]" label, adds an index page at the front and,
if needed, an "external links" page at the end, all cross-linked. The layout of the
annotated PDF is saved to indices/<pdf path>.meta.json so `add` can take positions
read off the annotated PDF.

CLI (no PyMuPDF needed):
  indices.py list PDF_PATH
  indices.py add PDF_PATH --title T --page N --y Y [--target PDF_PATH --label NAME]
  indices.py rm PDF_PATH --title T
PDF_PATH is relative to the reMarkable folder in the vault; N and Y are the 1-based page
and the height in points in the annotated PDF as it is now.
"""
import argparse
import json
import os
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
IDX = HERE / "indices"
STRIP = 20          # height of an inserted label strip (pt)
LINE = 18           # index line height (pt)
TOP = 70            # y of the first index entry (pt)
FONT_SIZE = 11
UNICODE_FONT = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"
INDEX_HEADER = "Índice do caderno"
EXTERNAL_HEADER = "Ligações exteriores"


def paths(rel):
    base = IDX / rel
    return base.with_name(base.name + ".json"), base.with_name(base.name + ".meta.json")


def load(rel):
    p, _ = paths(rel)
    return json.loads(p.read_text()) if p.exists() else {"topics": [], "external": []}


def mtime(rel):
    """Newest change among this document's entries and the indices its external links point to."""
    data = load(rel)
    files = [paths(rel)[0]] + [paths(e["target"])[0] for e in data["external"]]
    return max((f.stat().st_mtime for f in files if f.exists()), default=0)


def sort_key(s):
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def index_positions(titles):
    """y of each title's line on the index page (same layout apply() draws)."""
    return {t: TOP + i * LINE for i, t in enumerate(sorted(set(titles), key=sort_key))}


def ext_text(e):
    return f"[[{e['title']} ({e['label']})]]"


# ---------------------------------------------------------------- rendering side

def _cut_near(page, y, fitz):
    """A y close to (preferably just above) `y` where no stroke, text or image crosses."""
    rects = [d["rect"] for d in page.get_drawings()]
    rects += [fitz.Rect(b[:4]) for b in page.get_text("blocks")]
    for img in page.get_images(full=True):
        rects += page.get_image_rects(img[0])
    spans = sorted((r.y0 - 1, r.y1 + 1) for r in rects if r.y1 > r.y0 - 0.1)
    merged = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    gaps, prev = [], 0.0
    for a, b in merged:
        if a > prev:
            gaps.append((prev, a))
        prev = max(prev, b)
    gaps.append((prev, page.rect.height))
    best = None
    for g0, g1 in gaps:
        c = max(g0, g1 - 4)  # just above the content that follows the gap
        if g1 - g0 < 1:
            continue
        d = (y - c) if c <= y else 3 * (c - y)  # prefer lines above the anchor
        if d <= 400 and (best is None or d < best[0]):
            best = (d, c)
    if best is None:
        print(f"index: no blank line near y={y:.0f}, the label cuts through the writing")
    return best[1] if best else y


def apply(doc, pids, rel, fitz, tops=None):
    """Return a new annotated document (or `doc` unchanged if there are no entries)."""
    data = load(rel)
    _, meta_path = paths(rel)
    if not data["topics"] and not data["external"]:
        if meta_path.exists():
            meta_path.unlink()
        return doc
    font = UNICODE_FONT if os.path.exists(UNICODE_FONT) else None
    pos = {pid: i for i, pid in enumerate(pids)}
    items = {}  # source page index -> list of (y, kind, entry)
    for kind in ("topics", "external"):
        for e in data[kind]:
            if e["page"] not in pos:
                print(f"index: page of [[{e['title']}]] not in {rel} any more")
                continue
            y = e["y"]
            if e.get("stroke"):
                y = (tops or {}).get(e["page"], {}).get(e["stroke"])
                if y is None:
                    print(f"index: first stroke of [[{e['title']}]] in {rel} is gone, using the saved height")
                    y = e["y"]
            items.setdefault(pos[e["page"]], []).append((y, kind, e))
    has_index = bool(data["topics"])
    has_ext = bool(data["external"])
    shift = 1 if has_index else 0
    width = doc[0].rect.width
    idx_y = index_positions([e["title"] for e in data["topics"]])
    ext_list = sorted(data["external"], key=lambda e: sort_key(ext_text(e)))
    ext_y = {id(e): TOP + i * LINE for i, e in enumerate(ext_list)}

    out = fitz.open()
    meta = {"pages": []}
    if has_index:
        out.new_page(width=width, height=max(200, TOP + len(idx_y) * LINE + 40))
        meta["pages"].append({"kind": "index"})
    labels = []  # (out page, rect, kind, entry)
    for i, page in enumerate(doc):
        rect = page.rect
        todo = sorted(((_cut_near(page, y, fitz), kind, e) for y, kind, e in items.get(i, [])),
                      key=lambda t: t[0])
        if not todo:
            out.insert_pdf(doc, from_page=i, to_page=i)
            meta["pages"].append({"kind": "content", "pid": pids[i], "strips": []})
            continue
        newp = out.new_page(width=rect.width, height=rect.height + STRIP * len(todo))
        prev, off, strips = 0.0, 0.0, []
        for cut, kind, e in todo:
            if cut > prev:
                newp.show_pdf_page(fitz.Rect(0, prev + off, rect.width, cut + off), doc, i,
                                   clip=fitz.Rect(0, prev, rect.width, cut))
            text = f"[[{e['title']}]]" if kind == "topics" else ext_text(e)
            base = cut + off + STRIP - 6
            newp.insert_text((24, base), text, fontsize=FONT_SIZE, fontfile=font,
                             fontname="uni" if font else "helv", color=(0.1, 0.25, 0.7))
            labels.append((len(out) - 1, fitz.Rect(20, cut + off, rect.width - 20, cut + off + STRIP),
                           kind, e))
            strips.append([cut, STRIP])
            off += STRIP
            prev = cut
        if rect.height > prev:
            newp.show_pdf_page(fitz.Rect(0, prev + off, rect.width, rect.height + off), doc, i,
                               clip=fitz.Rect(0, prev, rect.width, rect.height))
        meta["pages"].append({"kind": "content", "pid": pids[i], "strips": strips})
    ext_page = None
    if has_ext:
        ext_page = len(out)
        out.new_page(width=width, height=max(200, TOP + len(ext_list) * LINE + 40))
        meta["pages"].append({"kind": "external"})

    kw = dict(fontsize=FONT_SIZE, fontfile=font, fontname="uni" if font else "helv")
    where = {}  # title -> (page, y) of its first label, for index entries
    for pno, r, kind, e in labels:
        if kind == "topics":
            where.setdefault(e["title"], (pno, r.y0))
            out[pno].insert_link({"kind": fitz.LINK_GOTO, "from": r, "page": 0,
                                  "to": fitz.Point(0, max(0, idx_y[e["title"]] - LINE))})
        else:
            out[pno].insert_link({"kind": fitz.LINK_GOTO, "from": r, "page": ext_page,
                                  "to": fitz.Point(0, max(0, ext_y[id(e)] - LINE))})
    if has_index:
        ip = out[0]
        ip.insert_text((24, 40), INDEX_HEADER, fontsize=16, fontfile=font,
                       fontname="uni" if font else "helv")
        for t, y in idx_y.items():
            pno, ly = where.get(t, (None, None))
            ip.insert_text((24, y), f"[[{t}]]" + (f"   p. {pno + 1}" if pno is not None else ""), **kw)
            if pno is not None:
                ip.insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(20, y - LINE + 4, width - 20, y + 4),
                                "page": pno, "to": fitz.Point(0, max(0, ly - 10))})
    if has_ext:
        ep = out[ext_page]
        ep.insert_text((24, 40), EXTERNAL_HEADER, fontsize=16, fontfile=font,
                       fontname="uni" if font else "helv")
        here_dir = os.path.dirname(rel)
        for e in ext_list:
            y = ext_y[id(e)]
            tgt = index_positions([t["title"] for t in load(e["target"])["topics"]])
            ep.insert_text((24, y), f"{ext_text(e)}  ->  {e['label']}: [[{e['title']}]]", **kw)
            ep.insert_link({"kind": fitz.LINK_GOTOR, "from": fitz.Rect(20, y - LINE + 4, width - 20, y + 4),
                            "file": os.path.relpath(e["target"], here_dir or "."), "page": 0,
                            "to": fitz.Point(0, max(0, tgt.get(e["title"], TOP) - LINE))})
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(json.dumps(meta))
    return out


# ---------------------------------------------------------------- CLI side

def to_source(rel, page, y):
    """Annotated-PDF (page, y) -> (reMarkable page id, y as rendered without indices)."""
    _, meta_path = paths(rel)
    if not meta_path.exists():
        sys.exit("no layout yet for this PDF: give --page-id and --orig-y, or wait for a sync")
    p = json.loads(meta_path.read_text())["pages"][page - 1]
    if p["kind"] != "content":
        sys.exit(f"page {page} is the {p['kind']} page, not notebook content")
    off = 0.0
    for cut, h in p["strips"]:
        if y >= cut + off + h:
            off += h
        elif y >= cut + off:
            return p["pid"], cut
    return p["pid"], y - off


def first_stroke_below(rel, pid, y):
    """Id of the first stroke starting within 60 pt below y on that page (None if there is
    none, e.g. typed text or a PDF-backed page: the label then keeps the saved height)."""
    import zipfile
    sys.path.insert(0, str(HERE))
    import render_notebook_page as rnp
    stem = Path(rel).name[:-4]
    raw = HERE / "cloud_raw" / Path(rel).parent
    for cand in (raw / (stem + ".rmdoc"), raw / (stem + ".pdf.rmdoc")):
        if cand.exists():
            z = zipfile.ZipFile(cand)
            if any(n.endswith(".pdf") for n in z.namelist()):
                return None
            name = next((n for n in z.namelist() if n.endswith(f"/{pid}.rm")), None)
            if name is None:
                return None
            _, tops = rnp.render_svg(z.read(name))
            below = [(t, k) for k, t in tops.items() if y - 2 <= t <= y + 60]
            return min(below)[1] if below else None
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["list", "add", "rm"])
    ap.add_argument("pdf")
    ap.add_argument("--title")
    ap.add_argument("--page", type=int)
    ap.add_argument("--y", type=float)
    ap.add_argument("--page-id")
    ap.add_argument("--orig-y", type=float)
    ap.add_argument("--target")
    ap.add_argument("--label")
    a = ap.parse_args()
    data = load(a.pdf)
    jpath, _ = paths(a.pdf)
    if a.cmd == "list":
        for k in ("topics", "external"):
            for e in sorted(data[k], key=lambda e: sort_key(e["title"])):
                extra = f"  -> {e['target']}" if k == "external" else ""
                print(f"{k[:3]}  {e['title']}  page={e['page']}  y={e['y']:.0f}{extra}")
        return
    if a.cmd == "rm":
        for k in ("topics", "external"):
            data[k] = [e for e in data[k] if e["title"] != a.title]
    else:
        if a.page_id:
            pid, y = a.page_id, a.orig_y
        else:
            pid, y = to_source(a.pdf, a.page, a.y)
        e = {"title": a.title, "page": pid, "y": round(y, 1)}
        stroke = first_stroke_below(a.pdf, pid, y)
        if stroke:
            e["stroke"] = stroke
        if a.target:
            e.update(target=a.target, label=a.label or Path(a.target).stem)
            data["external"].append(e)
        else:
            data["topics"].append(e)
    jpath.parent.mkdir(parents=True, exist_ok=True)
    jpath.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    print("ok")


if __name__ == "__main__":
    main()
