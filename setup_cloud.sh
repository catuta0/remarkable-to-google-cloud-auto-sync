#!/bin/zsh
# One-time setup for the wireless (reMarkable cloud) sync.
# Run in Terminal:  zsh ~/.remarkable-sync/setup_cloud.sh
set -eu
HERE="$HOME/.remarkable-sync"
cd "$HERE"
mkdir -p bin

# 1) Python >= 3.10 (needed by rmscene)
PY=""
for c in "$HOME/.homebrew/bin/python3" /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)' 2>/dev/null; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then
  BREW="$(command -v brew || echo "$HOME/.homebrew/bin/brew")"
  echo "No Python >= 3.10 found, installing with Homebrew..."
  "$BREW" install python@3.12
  PY="$("$BREW" --prefix)/bin/python3.12"
fi
echo "Using $PY ($("$PY" --version))"
[ -d venv-cloud ] || "$PY" -m venv venv-cloud
venv-cloud/bin/pip install -q --upgrade pip
venv-cloud/bin/pip install -q rmscene pymupdf

# 2) rmapi (ddvk fork) for macOS
if [ ! -x bin/rmapi ]; then
  URL="$(curl -fsSL --retry 2 --retry-all-errors https://api.github.com/repos/ddvk/rmapi/releases/latest 2>/dev/null \
    | "$PY" -c 'import sys,json
a=[x["browser_download_url"] for x in json.load(sys.stdin)["assets"]]
m=[u for u in a if "mac" in u.lower() or "darwin" in u.lower()]
arm=[u for u in m if any(k in u.lower() for k in ("arm","m1","apple"))]
print((arm or m)[0])' 2>/dev/null || true)"
  if [ -n "$URL" ]; then
    echo "Downloading $URL"
    TMP="$(mktemp -d)"; curl -fsSL --retry 3 --retry-all-errors "$URL" -o "$TMP/rmapi.pkg"
    case "$URL" in
      *.zip) unzip -q -o "$TMP/rmapi.pkg" -d "$TMP/x" ;;
      *) mkdir -p "$TMP/x"; tar -xzf "$TMP/rmapi.pkg" -C "$TMP/x" ;;
    esac
    cp "$(find "$TMP/x" -type f -name rmapi | head -1)" bin/rmapi
  else
    echo "GitHub not reachable; building rmapi with Go (via proxy.golang.org)..."
    BREW="$(command -v brew || echo /opt/homebrew/bin/brew)"
    command -v go >/dev/null 2>&1 || "$BREW" install go
    GO="$(command -v go || echo "$("$BREW" --prefix)/bin/go")"
    export GOPROXY=https://proxy.golang.org
    DIR="$(cd "$HOME" && "$GO" mod download -json github.com/ddvk/rmapi@latest | "$PY" -c 'import sys,json; print(json.load(sys.stdin)["Dir"])')"
    SRC="$(mktemp -d)"; cp -R "$DIR"/. "$SRC"; chmod -R u+w "$SRC"
    (cd "$SRC" && GOFLAGS=-mod=mod "$GO" build -o "$HERE/bin/rmapi" .)
  fi
  chmod +x bin/rmapi; xattr -d com.apple.quarantine bin/rmapi 2>/dev/null || true
fi

# 3) Authorize (one-time code from https://my.remarkable.com/device/desktop/connect)
export RMAPI_CONFIG="$HERE/rmapi.conf"
echo
echo "If asked, open https://my.remarkable.com/device/desktop/connect and paste the code here."
bin/rmapi ls /
echo
echo "Setup done. Running a first sync..."
"$HERE/run_sync.sh" || true
tail -n 15 "$HERE/sync.log"
