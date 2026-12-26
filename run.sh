#!/bin/bash
# Mac / Linux 用の起動。
# ---- 設定(変えるときは行の先頭の # を消す) ----
# export PORT=8000
# export HOST=127.0.0.1               # このPCだけで使うとき
# export ANYCASTER_KEEP_MINUTES=30
# export ANYCASTER_LOG_MONTHS=12     # 利用記録を残す月数。0 なら記録しない
# export ANYCASTER_MAX_UPLOAD_MB=300
# export ANYCASTER_MAX_OCR_PAGES=300
cd "$(dirname "$0")" || exit 1
if [ ! -x python/bin/python3 ]; then
  [ -x anycaster-portable/run.sh ] && exec anycaster-portable/run.sh
  echo "実行環境がありません。先に ./setup.sh を実行してください。" >&2
  exit 1
fi
exec python/bin/python3 serve.py
