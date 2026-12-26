"""利用記録。月ごとのCSVに、変換1回か受付できなかった1回を1行で足す。
ファイル名、中身、エラーの文面、IPアドレス、Cookieの値は書かない。書いてよいのは、このファイルの record() に渡した列だけ。"""
import csv
import hashlib
import io
import re
import secrets
import sys
import threading
import time
import unicodedata
from collections import Counter, deque
from pathlib import Path

from . import config

COLUMNS = ("日時", "利用者", "種別", "機能", "設定", "件数", "形式", "合計KB", "待ち秒", "処理秒", "結果", "分類", "欄", "入力値", "場所", "注意の件数")
_lock = threading.Lock()
_waiting = deque(maxlen=1000)       # まだ書けていない行。Windowsでは、Excelで開いている間は書けない
_salt = ("", b"")
_told = False


def who(owner):
    """日替わりの匿名の番号。混ぜる乱数はメモリだけに置くので、後からCookieと照らし合わせられない。"""
    global _salt
    if not owner:
        return ""
    with _lock:
        day = time.strftime("%Y-%m-%d")
        if _salt[0] != day:
            _salt = (day, secrets.token_bytes(32))
        return "u" + hashlib.sha256(_salt[1] + owner.encode()).hexdigest()[:8]


def _kind(c):
    if c.isspace():
        return "空白"
    if c.isdecimal():
        return "数字"
    name = unicodedata.name(c, "")
    for start, label in (("LATIN", "英字"), ("HIRAGANA", "かな"), ("KATAKANA", "かな"), ("CJK", "漢字")):
        if name.startswith(start):
            return label
    return "記号など"


def describe(value, digits):
    """入力値の書き方。digits(数字の欄)で、数字と区切りだけなら原文。電話番号や日付かもしれないものと、ほかの文字は、字数と種類だけにする。"""
    from .core import tidy
    s = tidy(value)
    if not s:
        return "(空欄)"
    if digits and len(s) <= 40 and re.fullmatch(r"[0-9,.\-]+", s) and not re.search(r"[0-9]{6}|[0-9]+-[0-9]+-[0-9]", s):
        return f"「{s}」"              # 括弧がないと、Excelが 1-3 を日付に変える
    return f"{len(s)}字({'、'.join(dict.fromkeys(_kind(c) for c in unicodedata.normalize('NFKC', value).strip()))})"


def formats(names):
    """形式ごとの件数。知らない拡張子は、名前の一部かもしれないので書かない。"""
    from .core import TOOLS
    known = {".zip"}.union(*(t.accept for t in TOOLS.values()))
    n = Counter(e[1:] if (e := Path(x).suffix.lower()) in known else "その他" for x in names)
    return " ".join(f"{k}:{v}" for k, v in n.most_common())


def settings(tool, opts):
    """選択式とオン・オフの設定だけ。自由に書く欄と、使われない欄は書かない。"""
    from .core import used
    show = {"select": str, "checks": "+".join, "bool": lambda v: "on" if v else "off"}
    return ";".join(f"{f['name']}={show[f['type']](opts[f['name']])}" for f in tool.fields if f["type"] in show and used(f, opts))


def place(e):
    """エラーが起きた場所。ファイル:関数:行。"""
    tb = e.__traceback__
    if not tb:
        return ""
    while tb.tb_next:
        tb = tb.tb_next
    return f"{Path(tb.tb_frame.f_code.co_filename).name}:{tb.tb_frame.f_code.co_name}:{tb.tb_lineno}"


def record(**row):
    """1行足す。書けなくても変換は止めない。"""
    if config.LOG_MONTHS <= 0:
        return
    now = time.localtime()
    row["日時"] = time.strftime("%Y-%m-%d %H:%M:%S", now)
    with _lock:
        _waiting.append((time.strftime("%Y-%m", now), [row.get(c, "") for c in COLUMNS]))
    flush()


def flush():
    global _told
    with _lock:
        try:
            while _waiting:
                month = _waiting[0][0]
                rows = [r for m, r in _waiting if m == month]
                path = config.LOG_DIR / f"usage-{month}.csv"
                path.parent.mkdir(parents=True, exist_ok=True)
                buf = io.StringIO()
                w = csv.writer(buf)
                new = not path.exists() or not path.stat().st_size
                w.writerows(([COLUMNS] if new else []) + rows)
                with open(path, "ab") as f:
                    f.write((b"\xef\xbb\xbf" if new else b"") + buf.getvalue().encode("utf-8", "replace"))
                for _ in rows:
                    _waiting.popleft()
            _told = False
        except OSError as e:
            if not _told:                   # 書けない間、同じ知らせをくり返さない
                print(time.strftime("%Y-%m-%d %H:%M:%S"), f"[注意] 利用記録を書けません({type(e).__name__})。書けるようになるまで、最大{_waiting.maxlen}行をメモリに置きます。", file=sys.stderr, flush=True)
            _told = True


def purge():
    """古い月を消す。今月と、その前の LOG_MONTHS か月分を残す。0(記録しない)のときは、前の記録に触らない。"""
    if config.LOG_MONTHS <= 0 or not config.LOG_DIR.is_dir():
        return
    now = time.localtime()
    for p in config.LOG_DIR.glob("usage-*.csv"):
        m = re.fullmatch(r"usage-(\d{4})-(\d{2})\.csv", p.name)
        if m and (now.tm_year - int(m[1])) * 12 + now.tm_mon - int(m[2]) > config.LOG_MONTHS:
            try:
                p.unlink()
            except OSError:                 # 開かれている。次の掃除で消す
                pass
