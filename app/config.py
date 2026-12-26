"""設定。環境変数で上書きできます。"""
import os
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
WORK = Path(os.environ.get("ANYCASTER_WORK", BASE / "work"))            # 一時フォルダ(中身は自動で消える)
NDLOCR_DIR = Path(os.environ.get("NDLOCR_DIR", BASE / "ndlocr-lite"))
MAX_UPLOAD_MB = int(os.environ.get("ANYCASTER_MAX_UPLOAD_MB", 300))    # 1回の合計
MAX_FILES = int(os.environ.get("ANYCASTER_MAX_FILES", 10000))          # 1回の件数(ZIPの中身も数える)
MAX_UNZIP_MB = int(os.environ.get("ANYCASTER_MAX_UNZIP_MB", 1000))     # ZIP展開後の合計
KEEP_MINUTES = int(os.environ.get("ANYCASTER_KEEP_MINUTES", 30))       # 受け取られない結果を消すまで
MAX_OCR_PAGES = int(os.environ.get("ANYCASTER_MAX_OCR_PAGES", 300))    # OCR 1回のページ数
MAX_EDIT_PAGES = int(os.environ.get("ANYCASTER_MAX_EDIT_PAGES", 500))  # 画像を見ながら並べ替えるときのページ数
LOG_DIR = Path(os.environ.get("ANYCASTER_LOG_DIR", BASE / "logs"))      # 利用記録(月ごとのCSV)
LOG_MONTHS = int(os.environ.get("ANYCASTER_LOG_MONTHS", 12))           # 今月の前に何か月分を残すか。0なら記録しない
MAX_QUEUE = int(os.environ.get("ANYCASTER_MAX_QUEUE", 50))             # 待ち行列の上限
