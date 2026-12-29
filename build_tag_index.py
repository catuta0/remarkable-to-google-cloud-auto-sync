#!/Users/rod/.remarkable-sync/venv/bin/python
"""Índice global de [[tags]] entre todos os PDFs do reMarkable, em Markdown para o Obsidian.

Uso: build_tag_index.py <pasta dos PDFs> <raiz do vault Obsidian>

Gera, dentro da pasta dos PDFs:
  _Índice de tags.md      todas as tags, com links para cada menção: [[caminho.pdf#page=N|...]]
  tags/<tag>.md           uma nota por tag (para [[tag]] nas tuas notas resolver diretamente)
A 1.ª menção de cada tag (caderno mais antigo, página mais baixa) é a âncora, marcada com ★.
"""
import os, re, sys, time, unicodedata
import fitz

PDF_ROOT = os.path.abspath(sys.argv[1])
VAULT = os.path.abspath(sys.argv[2])
INDEX_NAME = "_Índice de tags.md"
TAGS_DIR = os.path.join(PDF_ROOT, "tags")
BANNER = "<!-- gerado automaticamente por remarkable-sync; edições serão substituídas -->"
TAG_RE = re.compile(r"\[\[([^\[\]\n]{1,100}?)\]\]")
SKIP_DIRS = {"_apagados no tablet", "tags", ".obsidian"}


def scan():
    mentions = {}   # tag -> list of (mtime, vault_rel, caderno, page)
    files = 0
    for p in pdf_paths():
        f = os.path.basename(p)
        try:
            doc = fitz.open(p)
        except Exception:
            continue
        files += 1
        mtime = os.path.getmtime(p)
        rel = os.path.relpath(p, VAULT).replace(os.sep, "/")
        caderno = os.path.splitext(f)[0]
        for i, page in enumerate(doc):
            text = page.get_text()
            if text.lstrip().startswith(("Índice do caderno", "Ligações exteriores")):
                continue  # generated index pages (indices.py), the labels in the notes count
            for m in TAG_RE.findall(text):
                tag = " ".join(m.split())
                if tag:
                    mentions.setdefault(tag, []).append((mtime, rel, caderno, i + 1))
        doc.close()
    return mentions, files


def pdf_paths():
    """The rendered PDFs, found from the local cloud_raw copies: under launchd the
    Google Drive folder cannot be listed, only opened by path."""
    raw = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cloud_raw")
    for dp, dn, fn in os.walk(raw):
        for f in sorted(fn):
            if f.endswith(".rmdoc"):
                stem = f[:-6]
                name = stem if stem.lower().endswith(".pdf") else stem + ".pdf"
                p = os.path.join(PDF_ROOT, os.path.relpath(dp, raw), name)
                if os.path.exists(p):
                    yield os.path.normpath(p)


def safe_filename(tag):
    s = re.sub(r'[\x00-\x1f\x7f"*/:<>?\\|#^\[\]]', "-", tag).strip(" .")
    return (s or "tag")[:120]


def sort_key(tag):
    return unicodedata.normalize("NFKD", tag).encode("ascii", "ignore").decode().lower()


def link(rel, page, label):
    return f"[[{rel}#page={page}|{label}]]"


def render_tag_block(tag, occ):
    occ = sorted(occ, key=lambda o: (o[0], o[1], o[3]))   # caderno mais antigo primeiro, depois página
    lines = []
    anchor = occ[0]
    lines.append(f"★ Âncora: {link(anchor[1], anchor[3], f'{anchor[2]}, pág. {anchor[3]}')}")
    by_file = {}
    for mt, rel, cad, pg in occ:
        by_file.setdefault((mt, rel, cad), []).append(pg)
    for (mt, rel, cad), pages in sorted(by_file.items()):
        pages = sorted(set(pages))
        pl = ", ".join(link(rel, pg, str(pg)) for pg in pages)
        lines.append(f"- **{cad}** — pág. {pl}")
    return lines


def write(path, text):
    """Write via a new file and rename: overwriting in place is refused under launchd."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def main():
    mentions, files = scan()
    tags = sorted(mentions, key=sort_key)
    now = time.strftime("%Y-%m-%d %H:%M")

    # nota índice
    out = [BANNER, "", "# Índice de tags do reMarkable", "",
           f"Atualizado {now} · {len(tags)} tags · {sum(len(v) for v in mentions.values())} menções em {files} PDFs.",
           "Clica numa página para abrir o PDF nesse sítio. ★ = âncora (1.ª menção).", ""]
    for tag in tags:
        out.append(f"## {tag}")
        out.append(f"Nota: [[tags/{safe_filename(tag)}|{tag}]]")
        out += render_tag_block(tag, mentions[tag])
        out.append("")
    write(os.path.join(PDF_ROOT, INDEX_NAME), "\n".join(out))

    # uma nota por tag
    os.makedirs(TAGS_DIR, exist_ok=True)
    wanted = set()
    for tag in tags:
        name = safe_filename(tag) + ".md"
        wanted.add(name)
        body = [BANNER, "", f"# {tag}", "",
                f"{len(mentions[tag])} menções · atualizado {now}", ""] + render_tag_block(tag, mentions[tag]) + [
                "", f"Índice completo: [[{os.path.relpath(os.path.join(PDF_ROOT, INDEX_NAME), VAULT).replace(os.sep, '/')[:-3]}|_Índice de tags]]"]
        write(os.path.join(TAGS_DIR, name), "\n".join(body))
    # remover notas geradas de tags que já não existem (só as que têm o banner)
    for f in os.listdir(TAGS_DIR):
        p = os.path.join(TAGS_DIR, f)
        if f.endswith(".md") and f not in wanted:
            try:
                with open(p, encoding="utf-8") as fh:
                    if fh.readline().strip() == BANNER:
                        os.remove(p)
            except OSError:
                pass
    print(f"índice: {len(tags)} tags, {sum(len(v) for v in mentions.values())} menções, {files} PDFs lidos")


if __name__ == "__main__":
    main()
