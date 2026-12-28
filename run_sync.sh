#!/bin/zsh
# Corre o sync do reMarkable e depois reconstrói o índice de tags do Obsidian.
# Chamado pelo launchd (com.rod.remarkable-sync) de 15 em 15 min; também pode ser corrido à mão.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
VAULT="${RM_SYNC_VAULT:-/Users/rod/Library/CloudStorage/GoogleDrive-rodas.caseiro@gmail.com/My Drive/drive todo/util}"
DEST="$VAULT/Eng fisica/reMarkable"
LOG="$HERE/sync.log"
LOCK="$HERE/.lock"

# evitar execuções sobrepostas
if ! mkdir "$LOCK" 2>/dev/null; then
  if [ -n "$(find "$LOCK" -mmin +180 2>/dev/null)" ]; then rmdir "$LOCK"; mkdir "$LOCK" || exit 0; else exit 0; fi
fi
trap 'rmdir "$LOCK" 2>/dev/null' EXIT

# rodar o log quando passar de 5 MB
if [ -f "$LOG" ] && [ "$(stat -f %z "$LOG")" -gt 5000000 ]; then mv "$LOG" "$LOG.1"; fi

# a pasta do Drive tem de estar montada
if [ ! -d "$VAULT" ]; then echo "$(date '+%F %T') Drive não montado" >> "$LOG"; exit 0; fi

if [ -x "$HERE/bin/rmapi" ] && [ -f "$HERE/rmapi.conf" ] && [ -x "$HERE/venv-cloud/bin/python" ]; then
  # wireless: reMarkable cloud (rmapi + rmc/rmscene rendering)
  "$HERE/venv-cloud/bin/python" -c "import rmc" 2>/dev/null || "$HERE/venv-cloud/bin/pip" install -q --no-deps rmc >> "$LOG" 2>&1
  "$HERE/venv-cloud/bin/python" -I "$HERE/rm_cloud_sync.py" "$DEST" >> "$LOG" 2>&1
else
  # fallback: USB export by the tablet
  "$HERE/venv/bin/python" -I "$HERE/rm_sync.py" "$DEST" >> "$LOG" 2>&1
fi
rc=$?
# só reconstrói o índice se houve download/movimentação (ou se ainda não existe)
if grep -q "FIM: [1-9][0-9]* descarregados\|FIM: 0 descarregados ([0-9.]* MB), [1-9]" <(tail -n 3 "$LOG") || [ ! -f "$DEST/_Índice de tags.md" ]; then
  "$HERE/venv/bin/python" -I "$HERE/build_tag_index.py" "$DEST" "$VAULT" >> "$LOG" 2>&1
fi
exit $rc
