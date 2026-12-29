#!/usr/bin/env python3
"""Wireless reMarkable sync: pull changed documents from the reMarkable cloud
with rmapi, render handwriting to PDF (rmscene + PyMuPDF) and mirror the tablet
folder structure into DEST. Usage: rm_cloud_sync.py DEST"""
import importlib.util
import io
import json
import logging
import re
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import pymupdf as fitz
import rmc.exporters.svg as S
from rmscene import read_tree
from rmscene.tagged_block_common import CrdtId
from rmscene.text import TextDocument

HERE = Path(__file__).resolve().parent
RAW = HERE / "cloud_raw"
RMAPI = HERE / "bin" / "rmapi"
RENDER_VERSION = "3"  # bump to force re-rendering everything

_spec = importlib.util.spec_from_file_location("indices", HERE / "indices.py")
indices = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(indices)


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def pull():
    env = dict(os.environ, RMAPI_CONFIG=str(HERE / "rmapi.conf"))
    RAW.mkdir(exist_ok=True)
    r = subprocess.run([str(RMAPI), "-ni", "mget", "-i", "-o", str(RAW), "/"],
                       env=env, capture_output=True, text=True, timeout=1800)
    if r.returncode != 0:
        raise RuntimeError("rmapi failed: " + (r.stderr or r.stdout)[-800:])


def page_ids(content):
    cp = content.get("cPages")
    if cp:
        out = []
        for p in cp.get("pages", []):
            if p.get("deleted"):
                continue
            redir = p.get("redir", {}).get("value")
            out.append((p["id"], redir))
        return out
    return [(pid, i) for i, pid in enumerate(content.get("pages", []))]


logging.disable(logging.WARNING)  # rmscene/rmc format warnings are noise here
_orig_bap = S.build_anchor_pos


def _build_anchor_pos(text):
    """rmc maps the two special anchors to a fixed y=100; on current firmware
    they mean start/end of the page text, so place them there instead."""
    ap = _orig_bap(text)
    if text is not None:
        doc = TextDocument.from_scene_item(text)
        top = text.pos_y + S.TEXT_TOP_Y
        end = top + sum(S.LINE_HEIGHTS.get(p.style.value, 70) for p in doc.contents)
        ap[CrdtId(0, 281474976710654)] = top
        ap[CrdtId(0, 281474976710655)] = end
    return ap


S.build_anchor_pos = _build_anchor_pos


def notebook_page_pdf(rm_bytes):
    """Render a notebook page with the vendored Scrybble rmc fork (text wrapping,
    anchors) in a subprocess, so its rmscene/rmc never clash with the PyPI ones.
    Returns the page and {stroke id: top y} for the topic indices."""
    with tempfile.NamedTemporaryFile(suffix=".json") as tops:
        r = subprocess.run([sys.executable, "-I", str(HERE / "render_notebook_page.py"), tops.name],
                           input=rm_bytes, capture_output=True, timeout=300)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.decode(errors="replace")[-400:])
        return fitz.open("pdf", r.stdout), json.loads(Path(tops.name).read_text() or "{}")


def page_svg_pdf(rm_bytes, height_pt=None):
    """Render one .rm page to a one-page PDF (via rmc SVG). If height_pt is
    given the page box is fixed (overlay on a PDF page), else it grows with content."""
    tree = read_tree(io.BytesIO(rm_bytes))
    buf = io.StringIO()
    S.tree_to_svg(tree, buf)
    svg = buf.getvalue()
    vb = [float(v) for v in re.search(r'viewBox="([^"]+)"', svg).group(1).split()]
    if height_pt is None:
        y0 = min(0, vb[1])
        h = max(S.PAGE_HEIGHT_PT, vb[1] + vb[3]) - y0
    else:
        y0, h = 0, height_pt
    header = re.search(r"<svg[^>]*>", svg).group(0)
    svg = svg.replace(header, f'<svg xmlns="http://www.w3.org/2000/svg" width="{S.PAGE_WIDTH_PT}" '
                              f'height="{h}" viewBox="{-S.X_SHIFT} {y0} {S.PAGE_WIDTH_PT} {h}">', 1)
    src = fitz.open(stream=svg.encode(), filetype="svg")
    return fitz.open("pdf", src.convert_to_pdf())


def render(rmdoc, out_pdf, rel):
    z = zipfile.ZipFile(rmdoc)
    names = z.namelist()
    content_name = next(n for n in names if n.endswith(".content"))
    doc_id = content_name[:-len(".content")]
    content = json.loads(z.read(content_name))
    src_pdf = next((n for n in names if n.endswith(".pdf")), None)
    base = fitz.open(stream=z.read(src_pdf), filetype="pdf") if src_pdf else None
    out = fitz.open()
    pids, tops = [], {}
    for pid, redir in page_ids(content):
        pids.append(pid)
        rm_name = f"{doc_id}/{pid}.rm"
        has_rm = rm_name in names
        if base is not None and redir is not None and 0 <= redir < len(base):
            out.insert_pdf(base, from_page=redir, to_page=redir)
            if has_rm:
                page = out[-1]
                r = page.rect
                ov = page_svg_pdf(z.read(rm_name), S.PAGE_WIDTH_PT * r.height / r.width)
                page.show_pdf_page(r, ov, 0, overlay=True)
        elif has_rm:
            try:
                page_pdf, tops[pid] = notebook_page_pdf(z.read(rm_name))
                out.insert_pdf(page_pdf)
            except Exception:
                out.insert_pdf(page_svg_pdf(z.read(rm_name)))  # fallback: PyPI rmc
        else:
            out.new_page(width=S.PAGE_WIDTH_PT, height=S.PAGE_HEIGHT_PT)
    if len(out) == 0:
        return False
    out = indices.apply(out, pids, rel, fitz, tops)
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_pdf.with_suffix(".tmp.pdf")
    out.save(tmp, garbage=3, deflate=True)
    os.replace(tmp, out_pdf)
    return True


def main(dest):
    pull()
    marker = HERE / "render_version"
    force = not marker.exists() or marker.read_text().strip() != RENDER_VERSION
    empty_file = HERE / "empty_docs.json"
    empty = json.loads(empty_file.read_text()) if empty_file.exists() else {}
    n_ok = n_err = 0
    files = list(RAW.rglob("*.rmdoc")) + list(RAW.rglob("*.zip"))
    for f in sorted(files, key=lambda x: x.stat().st_mtime, reverse=True):  # newest first
        rel = f.relative_to(RAW)
        if rel.parts and rel.parts[0].lower() == "trash":
            continue
        name = rel.stem if rel.stem.lower().endswith(".pdf") else rel.stem + ".pdf"
        out = Path(dest) / rel.parent / name
        key = (rel.parent / name).as_posix()
        newest = max(f.stat().st_mtime, indices.mtime(key))
        if not force and out.exists() and out.stat().st_mtime >= newest:
            continue
        if not force and empty.get(str(rel)) == f.stat().st_mtime:
            continue  # document without pages, unchanged since last time
        try:
            if not render(f, out, key):
                empty[str(rel)] = f.stat().st_mtime
                continue
            n_ok += 1
            log(f"renderizado: {rel.parent / name}")
        except Exception as e:
            n_err += 1
            log(f"ERRO a renderizar {rel}: {e!r}")
    empty_file.write_text(json.dumps(empty))
    marker.write_text(RENDER_VERSION)
    log(f"FIM: {n_ok} descarregados (cloud), {n_err} erros")


if __name__ == "__main__":
    main(sys.argv[1])
