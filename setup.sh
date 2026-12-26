#!/bin/bash
# Mac / Linux 用。Pythonを含む実行環境を anycaster-portable に作る。管理者権限は要らない。
# ./setup.sh update とすると、ダウンロードせずにアプリだけを入れ替える。
set -euo pipefail
cd "$(dirname "$0")"
PYVER=3.13.18
TAG=20261215
OUT="$PWD/anycaster-portable"
DL="$PWD/download"

stop() { printf '[中止] %s\n' "$@" >&2; exit 1; }

case "${1:-}" in
  "") ;;
  update)
    [ -x "$OUT/python/bin/python3" ] || stop "実行環境がありません。先に ./setup.sh を実行してください。"
    case "$("$OUT/python/bin/python3" -V)" in
      "Python $PYVER") ;;
      *) stop "Python の版が変わっているため、アプリだけの入れ替えはできません。" "anycaster-portable フォルダを消して、./setup.sh を実行してください。" ;;
    esac
    echo "アプリを入れ替えています"
    exec "$OUT/python/bin/python3" -I setup.py "$OUT" "$DL" update ;;
  *) stop "使い方: ./setup.sh または ./setup.sh update" ;;
esac

case "$(uname -s)-$(uname -m)" in
  Darwin-arm64)               TARGET=aarch64-apple-darwin;      SHA=d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8 ;;
  Linux-x86_64)               TARGET=x86_64-unknown-linux-gnu;  SHA=ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7 ;;
  Linux-aarch64|Linux-arm64)  TARGET=aarch64-unknown-linux-gnu; SHA=6ba18019c976442543df14609e3c8d32943a85dff417900cea3fc9290a61748d ;;
  Darwin-x86_64) stop "Intel の Mac には対応していません。必要なライブラリ(cryptography)に Intel Mac 用の配布物がないためです。" ;;
  *) stop "この環境($(uname -s) $(uname -m))には対応していません。" ;;
esac
if [ "$(uname -s)" = Darwin ] && [ "$(sw_vers -productVersion | cut -d. -f1)" -lt 14 ]; then
  stop "macOS 14 以降が必要です(文字の読み取りに使う onnxruntime の条件)。"
fi
NAME="cpython-$PYVER+$TAG-$TARGET-install_only_stripped.tar.gz"
URL="https://github.com/astral-sh/python-build-standalone/releases/download/$TAG/${NAME/+/%2B}"

command -v curl >/dev/null || stop "curl が必要です。"
[ ! -e "$OUT" ] || stop "既にフォルダがあります: $OUT" "アプリだけを新しくするなら  ./setup.sh update  を実行してください。" "最初から作り直すなら、フォルダを消してから実行してください。"
mkdir -p "$DL"

echo "[1/2] Python $PYVER をダウンロードしています"
if [ ! -f "$DL/$NAME" ]; then
  if ! curl -fL --retry 2 -o "$DL/$NAME.part" "$URL"; then
    rm -f "$DL/$NAME.part"
    stop "ダウンロードできませんでした。プロキシが必要なら、先に  export HTTPS_PROXY=http://プロキシ:ポート  を実行してください。" \
         "ブラウザで次のURLから保存し、download フォルダに置いても進められます: $URL"
  fi
  mv "$DL/$NAME.part" "$DL/$NAME"
fi
if command -v sha256sum >/dev/null; then GOT=$(sha256sum "$DL/$NAME"); else GOT=$(shasum -a 256 "$DL/$NAME"); fi
[ "${GOT%% *}" = "$SHA" ] || stop "Pythonのファイルが壊れているか、書き換えられています。download フォルダを消して、もう一度実行してください。"
mkdir -p "$OUT"
tar -xzf "$DL/$NAME" -C "$OUT"

echo "[2/2] 環境を組み立てています"
"$OUT/python/bin/python3" -I setup.py "$OUT" "$DL"
