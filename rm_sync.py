#!/Users/rod/.remarkable-sync/venv/bin/python
"""Sincroniza todo o reMarkable (via interface web USB, 10.11.99.1) para uma pasta local em PDF.

- Só faz algo se o tablet estiver ligado por USB com "Ligação USB" ativa; caso contrário sai em silêncio.
- Incremental: só volta a descarregar documentos cuja data de modificação no tablet mudou.
- Renomeados/movidos no tablet: move o PDF local em vez de o descarregar outra vez.
- Apagados no tablet: move o PDF local para "_apagados no tablet/" (nunca apaga).
- Estado em state.json (id -> caminho, data de modificação, tamanho).
Mesmas chamadas HTTP que o chopikus/rm-exporter: POST /documents/<id>, GET /download/<id>/pdf.
"""
import json, os, re, sys, time, shutil, socket, urllib.request

TABLET = os.environ.get("RM_TABLET", "10.11.99.1")
DEST = sys.argv[1]
HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(HERE, "state.json")
STAGING = os.path.join(HERE, "staging")
TRASH_DIR = "_apagados no tablet"
UA = "Mozilla/5.0 (U; Linux x86_64; en-US) Gecko/20100101 Firefox/133.0"


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def req(method, path, timeout):
    r = urllib.request.Request("http://" + TABLET + path, data=b"" if method == "POST" else None, method=method,
                               headers={"Accept": "*/*", "Connection": "keep-alive", "User-Agent": UA})
    return urllib.request.urlopen(r, timeout=timeout)


def tablet_up():
    host, _, port = TABLET.partition(":")
    try:
        with socket.create_connection((host, int(port or 80)), timeout=3):
            return True
    except OSError:
        return False


def list_dir(doc_id):
    for attempt in range(6):
        try:
            with req("POST", "/documents/" + doc_id, 20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            log(f"  listar {doc_id!r} falhou ({e}), tentativa {attempt + 1}")
            time.sleep(3)
    raise RuntimeError("não consegui listar " + repr(doc_id))


def normalize(name):
    return re.sub(r'[\x00-\x1f\x7f"*/:<>?\\|]', "-", name).strip() or "sem nome"


def walk_tablet():
    """Devolve lista de dicts: id, parent, parts (caminho no tablet), modified."""
    docs, queue = [], [("", [])]
    while queue:
        cur, parts = queue.pop(0)
        for item in list_dir(cur):
            name = item.get("VissibleName", "sem nome")
            if item.get("Type") == "CollectionType":
                queue.append((item["ID"], parts + [name]))
            else:
                docs.append({"id": item["ID"], "parent": cur, "parts": parts + [name],
                             "modified": item.get("ModifiedClient", ""), "type": item.get("fileType", "")})
    return docs


def target_path(parts):
    rel = [normalize(x) for x in parts]
    if not rel[-1].lower().endswith(".pdf"):
        rel[-1] += ".pdf"
    return os.path.join(*rel)


def is_valid_pdf(path):
    try:
        with open(path, "rb") as f:
            return os.path.getsize(path) > 0 and f.read(5) == b"%PDF-"
    except OSError:
        return False


def download(doc, out_path):
    os.makedirs(STAGING, exist_ok=True)
    tmp = os.path.join(STAGING, doc["id"] + ".pdf.part")
    for attempt in range(4):
        try:
            time.sleep(0.15)
            req("POST", "/documents/" + doc["parent"], 10).read()   # "lookupDir", como o rm-exporter
            time.sleep(0.15)
            with req("GET", f"/download/{doc['id']}/pdf", 900) as resp, open(tmp, "wb") as f:
                while True:
                    chunk = resp.read(1 << 16)
                    if not chunk:
                        break
                    f.write(chunk)
            if not is_valid_pdf(tmp):
                raise RuntimeError("resposta não é um PDF")
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
            shutil.move(tmp, out_path)
            return os.path.getsize(out_path)
        except Exception as e:
            log(f"  download falhou ({e}), tentativa {attempt + 1}")
            time.sleep(5)
    try:
        os.remove(tmp)
    except OSError:
        pass
    return None


def free_path(base_abs, my_id, planned):
    """Caminho livre para o documento my_id. Evita colidir com caminhos planeados de OUTROS documentos
    e com PDFs válidos que já existam no disco e não pertençam a nenhum documento conhecido."""
    out, n = base_abs, 1
    while True:
        key = out.lower()
        other = planned.get(key)
        if other is not None and other != my_id:
            pass
        elif other is None and os.path.exists(out) and is_valid_pdf(out):
            pass
        else:
            return out
        root, ext = os.path.splitext(base_abs)
        out = f"{root}-{n}{ext}"
        n += 1


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, STATE_FILE)


def adopt_existing(state, docs):
    """Primeira execução: adota PDFs já exportados (mesmo caminho) sem os voltar a descarregar."""
    adopted = 0
    for d in docs:
        if d["id"] in state:
            continue
        rel = target_path(d["parts"])
        abs_path = os.path.join(DEST, rel)
        if is_valid_pdf(abs_path):
            # Só se considera atualizado se o PDF local for posterior à modificação no tablet;
            # caso contrário fica com modified="" e é descarregado de novo nesta execução.
            up_to_date = os.path.getmtime(abs_path) >= parse_rm_time(d["modified"])
            state[d["id"]] = {"path": rel, "modified": d["modified"] if up_to_date else "",
                              "size": os.path.getsize(abs_path)}
            adopted += 1
    return adopted


def parse_rm_time(s):
    """'2026-01-02T10:00:00.000Z' -> epoch (0 se não der para interpretar)."""
    try:
        import calendar
        return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"))
    except Exception:
        return 0


def main():
    if not tablet_up():
        log("tablet não está ligado por USB (ou 'Ligação USB' desativada); nada a fazer")
        return 0
    log("tablet ligado; a ler a árvore de documentos")
    docs = walk_tablet()
    log(f"{len(docs)} documentos no tablet")
    os.makedirs(DEST, exist_ok=True)

    state = load_state()
    adopted = adopt_existing(state, docs)
    if adopted:
        log(f"{adopted} PDFs já existentes adotados sem novo download")

    ids_now = {d["id"] for d in docs}
    planned = {}   # caminho absoluto (minúsculas) -> id do documento que o ocupa
    downloaded = moved = unchanged = failed = 0
    bytes_total = 0

    # 1) renomeados/movidos no tablet: mover o ficheiro local
    for d in docs:
        rel = target_path(d["parts"])
        st = state.get(d["id"])
        if st and is_valid_pdf(os.path.join(DEST, st["path"])):
            if st["path"] != rel:
                new_abs = free_path(os.path.join(DEST, rel), d["id"], planned)
                os.makedirs(os.path.dirname(new_abs), exist_ok=True)
                shutil.move(os.path.join(DEST, st["path"]), new_abs)
                st["path"] = os.path.relpath(new_abs, DEST)
                moved += 1
                log(f"movido: {st['path']}")
            planned[os.path.join(DEST, st["path"]).lower()] = d["id"]
    if moved:
        save_state(state)

    # 2) novos ou modificados: descarregar
    for d in docs:
        st = state.get(d["id"])
        current_ok = bool(st) and is_valid_pdf(os.path.join(DEST, st["path"]))
        if current_ok and st.get("modified") == d["modified"]:
            unchanged += 1
            continue
        if current_ok:
            out_abs = os.path.join(DEST, st["path"])
        else:
            out_abs = free_path(os.path.join(DEST, target_path(d["parts"])), d["id"], planned)
            planned[out_abs.lower()] = d["id"]
        log(("atualizar: " if current_ok else "novo: ") + "/".join(d["parts"]))
        size = download(d, out_abs)
        if size is None:
            failed += 1
            log("  FALHOU: " + "/".join(d["parts"]))
            continue
        state[d["id"]] = {"path": os.path.relpath(out_abs, DEST), "modified": d["modified"], "size": size}
        downloaded += 1
        bytes_total += size
        log(f"  ok {size / 1e6:.1f} MB")
        save_state(state)

    # 3) apagados no tablet: mover para _apagados (nunca apagar)
    trashed = 0
    for doc_id in [i for i in state if i not in ids_now]:
        src = os.path.join(DEST, state[doc_id]["path"])
        if os.path.exists(src):
            dst = os.path.join(DEST, TRASH_DIR, state[doc_id]["path"])
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(src, dst)
            log(f"apagado no tablet, movido para {TRASH_DIR}: {state[doc_id]['path']}")
            trashed += 1
        del state[doc_id]
    save_state(state)
    log(f"FIM: {downloaded} descarregados ({bytes_total / 1e6:.1f} MB), {moved} movidos, {unchanged} inalterados, "
        f"{trashed} apagados no tablet, {failed} falhas")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
