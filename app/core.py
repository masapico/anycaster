"""受付(ジョブ)の管理と、機能を登録する仕組み。"""
import itertools
import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
import unicodedata
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import config


class UserError(Exception):
    """利用者にそのまま見せてよいエラー。"""


class Cancelled(Exception):
    pass


TOOLS = {}


def register(tool):
    """機能を登録する。新しい機能は app/tools/ に1ファイル足すだけで画面にも出る。"""
    TOOLS[tool.id] = tool()
    return tool


class Tool:
    id = name = short = summary = ""    # short は一覧に出す短い名前
    group = "その他"       # 一覧での分類
    topic = ""             # 画面の「これは何?」で開く説明(static/help.js の TOPICS)
    accept = ()            # 受け付ける拡張子
    fields = ()            # 画面に出す指定項目
    queue = "light"        # 重い処理は "heavy"(1件ずつ順番に処理)
    hidden = False         # 画面の部品が裏で使うもの。変換の一覧と「あなたの変換」に出さない
    trial = None           # 変換する前に1件だけ試せる条件。{"指定の名前": [値, ...]} の全部に合うとき。{} はいつでも
    def available(self):   # 使えないときは理由の文字列を返す
        return None
    def run(self, ctx, files, opts):
        raise NotImplementedError


def field(name, label, type, default, options=None, help="", when=None, advanced=False, notes=None, topic=""):
    """type: select / checks(複数選択) / bool / text / pages(ページの並び。[[ファイル, ページ, 回転], ...])
    when: {"ほかの指定の名前": [値, ...]} のときだけ画面に出す。辞書のリストなら、どれかに合えば出す。advanced: 「詳しい設定」にたたむ。どちらも画面の出し分けだけに使う。
    notes: {値: 文} その値を選んだときに出す注意。topic: 「これは何?」で開く説明(static/help.js の TOPICS)。"""
    return dict(name=name, label=label, type=type, default=default,
                options=[dict(value=v, label=l) for v, l in (options or [])], help=help, when=when, advanced=advanced,
                notes=notes or {}, topic=topic)


def safe_name(name, fallback="file"):
    name = unicodedata.normalize("NFC", str(name)).replace("\\", "/").split("/")[-1]
    name = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', "_", name).strip(" .")
    stem, dot, ext = name.rpartition(".")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", stem or name):
        name = "_" + name
    if len(name) > 120:
        name = name[:100] + (dot + ext[:15] if dot else "")
    return name or fallback


def natural(name):
    """2 が 10 より前に来る並べ方のキー。"""
    return [(0, int(x), "") if x.isdecimal() else (1, 0, x.lower()) for x in re.findall(r"\d+|\D+", name)]


def unique_path(folder, name):
    p = folder / name
    n = 2
    while p.exists():
        p = folder / f"{Path(name).stem}_{n}{Path(name).suffix}"
        n += 1
    return p


RUN = None                  # この起動だけで使う一時フォルダ
_seq = itertools.count(1)
QUEUES = {"heavy": "文字の読み取り", "light": "そのほかの変換"}


def log_error(where, e):
    """ログには場所と種類だけを残す。ファイル名や中身は書かない。"""
    tb, at = e.__traceback__, []
    while tb:
        at.append(f"{Path(tb.tb_frame.f_code.co_filename).name}:{tb.tb_lineno}")
        tb = tb.tb_next
    print(time.strftime("%Y-%m-%d %H:%M:%S"), f"[エラー] {where}: {type(e).__name__} ({' > '.join(at[-6:])})", file=sys.stderr, flush=True)


class Job:
    def __init__(self, tool, opts, owner, trial=False):
        self.id = secrets.token_urlsafe(18)     # 推測できない番号。知っている人だけが受け取れる
        self.tool, self.opts, self.owner = tool, opts, owner
        self.trial = trial                      # 変換する前の確認。「あなたの変換」に出さない
        self.queue = "quick" if trial else tool.queue
        self.seq = next(_seq)
        self.dir = RUN / self.id
        self.inp, self.outdir = self.dir / "in", self.dir / "out"
        self.inp.mkdir(parents=True)
        self.outdir.mkdir()
        self.state = "waiting"                  # waiting / running / done / received / error / cancelled
        self.finished = None
        self.done = self.total = 0
        self.label = ""
        self.warnings, self.error = [], None
        self.lost = None                        # 変換先の文字コードにない文字。lose() で足す
        self.shown = None                       # プレビューを、結果と同じ「失われた後」の文字にする関数
        self.preview = None
        self.raw = None                         # 書き出したCSVの冒頭を、文字のままで
        self.summary = ""
        self.files = []
        self.input_count = 0
        self.order = []                         # 出された順のファイル
        self.title = ""
        self.cancel = threading.Event()

    # --- 機能側から使うもの ---
    def out(self, name):
        return unique_path(self.outdir, safe_name(name))

    def warn(self, msg):
        if len(self.warnings) < 200:
            self.warnings.append(msg)
        elif len(self.warnings) == 200:
            self.warnings.append("注意が200件を超えたため、以降は省略しました。")

    def lose(self, encoding, items):
        """失われた文字を記録する。一覧は種類ごとに50件まで、count は全部の数。"""
        self.lost = self.lost or dict(encoding=encoding, count=0, items=[])
        self.lost["count"] += len(items)
        seen = Counter(x["kind"] for x in self.lost["items"])
        for x in items:
            if seen[x["kind"]] < 50:
                seen[x["kind"]] += 1
                self.lost["items"].append(x)

    def progress(self, done, total, label=""):
        if self.cancel.is_set():
            raise Cancelled()
        self.done, self.total, self.label = done, total, label

    def public(self):
        ahead = 0
        if self.state == "waiting":
            ahead = sum(1 for j in list(JOBS.values()) if j.state in ("waiting", "running")
                        and j.queue == self.queue and j.seq < self.seq)
        return dict(id=self.id, tool=self.tool.id, tool_name=self.tool.name, title=self.title,
                    state=self.state, ahead=ahead, done=self.done, total=self.total, label=self.label,
                    warnings=self.warnings, error=self.error, lost=self.lost, preview=self.preview, raw=self.raw, summary=self.summary,
                    files=[dict(name=f.name, size=f.stat().st_size) for f in self.files if f.exists()],
                    finished=self.finished,
                    expires=(self.finished + config.KEEP_MINUTES * 60) if self.finished else None)


JOBS = {}
_pools = {"light": ThreadPoolExecutor(2, "light"), "heavy": ThreadPoolExecutor(1, "heavy"),
          "quick": ThreadPoolExecutor(2, "quick")}      # 変換する前の確認。長い変換の後ろで待たせない


def expand_inputs(job):
    """アップロードされたZIPを安全に展開し、対象ファイルの一覧を返す。"""
    accept = tuple(e.lower() for e in job.tool.accept)
    files, skipped, total = [], [], 0
    for p in job.order:
        if p.suffix.lower() == ".zip" and ".zip" not in accept:
            try:
                z = zipfile.ZipFile(p)
            except zipfile.BadZipFile:
                raise UserError(f"{p.name}: ZIPとして開けません。")
            sub = job.dir / "unz"
            sub.mkdir(exist_ok=True)
            with z:
                for info in sorted(z.infolist(), key=lambda i: natural(i.filename)):
                    if info.is_dir() or "__MACOSX" in info.filename:
                        continue
                    name = info.filename
                    if not info.flag_bits & 0x800:      # WindowsのZIPはファイル名がShift_JIS
                        try:
                            name = name.encode("cp437").decode("cp932")
                        except (UnicodeEncodeError, UnicodeDecodeError):
                            pass
                    name = safe_name(name)
                    if not name.lower().endswith(accept):
                        skipped.append(name)
                        continue
                    if info.flag_bits & 1:
                        raise UserError(f"{p.name}: パスワード付きZIPは開けません。解除してから出してください。")
                    if len(files) >= config.MAX_FILES:
                        raise UserError(f"ファイル数の上限({config.MAX_FILES}件)を超えています。")
                    dst = unique_path(sub, name)
                    with z.open(info) as r, open(dst, "wb") as w:
                        while chunk := r.read(1 << 20):     # 申告サイズは信用せず実量で数える
                            total += len(chunk)
                            if total > config.MAX_UNZIP_MB << 20:
                                raise UserError(f"ZIPの中身が大きすぎます(上限 {config.MAX_UNZIP_MB}MB)。")
                            w.write(chunk)
                    files.append(dst)
        elif p.name.lower().endswith(accept):
            files.append(p)
        else:
            skipped.append(p.name)
    if skipped:
        job.warn(f"対象外の形式のため読まなかったファイルが{len(skipped)}件あります: "
                 + "、".join(skipped[:5]) + (" ほか" if len(skipped) > 5 else ""))
    if not files:
        raise UserError("処理できるファイルがありません。受け付ける形式: " + " ".join(job.tool.accept) + "(ZIPにまとめたものも可)")
    return files


def _run(job):
    if job.cancel.is_set():
        _finish(job, "cancelled")
        return
    job.state = "running"
    try:
        files = expand_inputs(job)
        job.input_count = len(files)
        job.tool.run(job, files, job.opts)
        if job.shown and job.preview:
            p, f = job.preview, job.shown
            job.preview = {**p, "text": f(p["text"])} if p["kind"] == "text" else {**p, "header": [f(v) for v in p["header"]], "rows": [[f(v) for v in r] for r in p["rows"]]}
        job.files = sorted(p for p in job.outdir.iterdir() if p.is_file())
        if not job.files and not (job.tool.hidden and job.preview):
            raise UserError("出力できる内容がありませんでした。" + (" " + job.warnings[0] if job.warnings else ""))
        if len(job.files) > 1 and not job.tool.hidden and not job.trial:      # 複数あるときのまとめ取り用
            with zipfile.ZipFile(job.dir / "all.zip", "w", zipfile.ZIP_DEFLATED) as z:
                for f in job.files:
                    z.write(f, f.name)
        _finish(job, "done")
    except Cancelled:
        _finish(job, "cancelled")
    except UserError as e:
        job.error = str(e)
        _finish(job, "error")
    except MemoryError:
        job.error = "メモリが足りません。ファイルを分けて出してください。"
        _finish(job, "error")
    except Exception as e:
        log_error(job.tool.id, e)
        job.error = "処理中に想定外のエラーが起きました。時刻を管理者に伝えて、サーバーの画面に出た記録を確認してもらってください。"
        _finish(job, "error")


def _finish(job, state):
    if state != "done":
        job.files = []
        shutil.rmtree(job.outdir, ignore_errors=True)
    shutil.rmtree(job.inp, ignore_errors=True)      # 原本は処理が終わりしだい消す
    shutil.rmtree(job.dir / "unz", ignore_errors=True)
    job.finished = time.time()
    job.state = state
    if job.id not in JOBS:                          # 処理中に削除された
        shutil.rmtree(job.dir, ignore_errors=True)


def mine(owner):
    return [j.public() for j in sorted(JOBS.values(), key=lambda j: -j.seq) if j.owner == owner and not j.tool.hidden and not j.trial]


def load_status():
    """全員に見せてよい混み具合。件数だけを数え、誰の何かは含めない。"""
    jobs = list(JOBS.values())
    return [dict(name=n, running=sum(j.state == "running" and j.queue == q for j in jobs),
                 waiting=sum(j.state == "waiting" and j.queue == q for j in jobs)) for q, n in QUEUES.items()]


def received(job):
    """受け取り済みの結果を、ファイルもプレビューも消す。"""
    job.files, job.preview, job.raw, job.lost, job.warnings, job.state = [], None, None, None, [], "received"
    shutil.rmtree(job.dir, ignore_errors=True)


def submit(job):
    JOBS[job.id] = job
    _pools[job.queue].submit(_run, job)


def delete(job):
    job.cancel.set()
    JOBS.pop(job.id, None)
    if job.state not in ("running",):
        shutil.rmtree(job.dir, ignore_errors=True)


def sweep():
    """期限切れと、消し残し(Windowsで使用中だったファイルなど)を片づける。"""
    limit = time.time() - config.KEEP_MINUTES * 60
    for job in list(JOBS.values()):
        if job.finished and job.finished < limit:
            delete(job)
        elif job.finished:
            for d in (job.inp, job.dir / "unz"):
                if d.exists():
                    shutil.rmtree(d, ignore_errors=True)
            if job.state != "done" and job.dir.exists():
                shutil.rmtree(job.dir, ignore_errors=True)
    for d in RUN.iterdir():
        if d.is_dir() and d.name != "tmp" and d.name not in JOBS:
            shutil.rmtree(d, ignore_errors=True)


def janitor():
    while True:
        time.sleep(30)
        try:
            sweep()
        except Exception as e:
            log_error("掃除", e)


def startup():
    """前回の残りを消し、この起動専用の一時フォルダを作る。消すのは自分が作った run-* だけ。"""
    global RUN
    config.WORK.mkdir(parents=True, exist_ok=True)
    for old in config.WORK.glob("run-*"):
        shutil.rmtree(old, ignore_errors=True)
    RUN = config.WORK / f"run-{os.getpid()}-{secrets.token_hex(4)}"
    (RUN / "tmp").mkdir(parents=True)
    tempfile.tempdir = str(RUN / "tmp")         # 受信途中の一時ファイルもここに置き、残さない
    threading.Thread(target=janitor, daemon=True).start()


def shutdown():
    for j in list(JOBS.values()):
        j.cancel.set()
    JOBS.clear()
    shutil.rmtree(RUN, ignore_errors=True)
