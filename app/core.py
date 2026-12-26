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

from . import config, usage


class UserError(Exception):
    """利用者にそのまま見せてよいエラー。
    kind: 利用記録での分類(ファイル / 入力 / 上限)。field: 原因になった指定の名前。文面はファイル名を含むので記録しない。"""
    def __init__(self, msg, kind="ファイル", field=""):
        super().__init__(msg)
        self.kind, self.field = kind, field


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


def field(name, label, type, default, options=None, help="", when=None, advanced=False, notes=None, topic="", check=None, required=None):
    """type: select / checks(複数選択) / bool / text / pages(ページの並び。[[ファイル, ページ, 回転], ...])
    when: {"ほかの指定の名前": [値, ...]} のときだけ画面に出す。辞書のリストなら、どれかに合えば出す。advanced: 「詳しい設定」にたたむ。どちらも画面の出し分けだけに使う。
    notes: {値: 文} その値を選んだときに出す注意。topic: 「これは何?」で開く説明(static/help.js の TOPICS)。
    check: text の書き方の規則(CHECKS の名前)。画面と受付の両方で確かめる。required: when と同じ形。合うときは空欄にできない。"""
    return dict(name=name, label=label, type=type, default=default,
                options=[dict(value=v, label=l) for v, l in (options or [])], help=help, when=when, advanced=advanced,
                notes=notes or {}, topic=topic, check=CHECKS[check] if check else None, required=required)


_N = "0*[1-9][0-9]*"
# text の書き方の規則。tidy() した後の値を見る。画面(static/form.js)にも同じものを渡すので、PythonとJavaScriptの両方で通じる正規表現にする
CHECKS = {
    "pages": dict(pattern=f",*{_N}(-({_N})?)?(,{_N}(-({_N})?)?)*,*", empty=True, message="「1-3,5」や「8-」(8ページから最後まで)のように、小さい番号から入れてください。"),
    "row": dict(pattern=f"0+|{_N}(-{_N})?", empty=True, message="「3」や「3-4」のように、小さい行番号から入れてください。「0」は見出しなしです。"),
    "from0": dict(pattern="[0-9]{1,5}", empty=False, message="0以上の数字(5桁まで)で入れてください。例: 1"),
    "from1": dict(pattern="(?=.{1,5}$)" + _N, empty=False, message="1以上の数字(5桁まで)で入れてください。例: 1"),
    "mm": dict(pattern=r"[0-9]{1,3}(\.[0-9]+)?", empty=False, message="「10」や「7.5」のように、数字で入れてください。"),
}


def tidy(value):
    """数字の欄の書き方をそろえる。全角、いろいろな横線、読点を受け付ける。static/form.js の tidy と同じ働きにする。"""
    s = re.sub("[~〜ー−‐‑‒–—―]", "-", unicodedata.normalize("NFKC", value)).replace("、", ",")
    return re.sub(r"\s*([-,])\s*", r"\1", s).strip()


def used(f, opts):
    """その指定が、いまの組み合わせで使われるか(画面に出るか)。"""
    return not f["when"] or matches(f["when"], opts)


def matches(when, opts):
    listed = lambda v: v if isinstance(v, list) else [v]
    return any(all(any(x in want for x in listed(opts[k])) for k, want in w.items()) for w in listed(when))


def problem(f, opts):
    """text の指定の間違い。なければ None。"""
    s, c = tidy(opts[f["name"]]), f["check"]
    if not s:
        return "空欄にはできません。" + c["message"] if f["required"] and matches(f["required"], opts) else None if c["empty"] else c["message"]
    ok = re.fullmatch(c["pattern"], s) and all(int(a) <= int(b) for a, b in re.findall(r"([0-9]+)-([0-9]+)", s))
    return None if ok else c["message"]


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
        self.created, self.started = time.time(), None
        self.size, self.formats = 0, ""         # 利用記録に書く
        self.trouble, self.failed = None, 0     # 変換できなかったファイルの、最初の原因と件数
        self.fault = {}                         # 全体が失敗した原因

    # --- 機能側から使うもの ---
    def out(self, name):
        return unique_path(self.outdir, safe_name(name))

    def warn(self, msg):
        if len(self.warnings) < 200:
            self.warnings.append(msg)
        elif len(self.warnings) == 200:
            self.warnings.append("注意が200件を超えたため、以降は省略しました。")

    def skip(self, e, suffix=""):
        """変換できなかったファイルを知らせて、続ける。e は UserError か文。"""
        self.warn(f"{e}{suffix}")
        self.miss(e)

    def miss(self, e=None):
        """変換できなかったことを、画面には出さずに記録だけする。"""
        self.failed += 1
        if self.trouble is None:
            if isinstance(e, Exception):
                self.trouble = self.cause(e)
            else:                               # 例外にせず文で知らせた所。呼んだ場所を書く
                at = sys._getframe(1)
                while at.f_code.co_name in ("skip", "miss"):
                    at = at.f_back
                self.trouble = dict(分類="ファイル", 場所=f"{Path(at.f_code.co_filename).name}:{at.f_code.co_name}:{at.f_lineno}")

    def cause(self, e):
        """利用記録に書く原因。文面は使わない。"""
        if not isinstance(e, UserError):
            return dict(分類="想定外", 場所=f"{type(e).__name__} {usage.place(e)}".strip())
        f = next((f for f in self.tool.fields if f["name"] == e.field), None)
        return dict(分類=e.kind, 欄=e.field, 入力値=usage.describe(self.opts[e.field], bool(f["check"])) if f and f["type"] == "text" else "", 場所=usage.place(e))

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
                        raise UserError(f"ファイル数の上限({config.MAX_FILES}件)を超えています。", "上限")
                    dst = unique_path(sub, name)
                    with z.open(info) as r, open(dst, "wb") as w:
                        while chunk := r.read(1 << 20):     # 申告サイズは信用せず実量で数える
                            total += len(chunk)
                            if total > config.MAX_UNZIP_MB << 20:
                                raise UserError(f"ZIPの中身が大きすぎます(上限 {config.MAX_UNZIP_MB}MB)。", "上限")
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
    job.state, job.started = "running", time.time()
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
        job.fault = job.trouble if job.trouble and e.kind == "ファイル" else job.cause(e)     # 「変換できたファイルがない」より、もとの原因を残す
        _finish(job, "error")
    except MemoryError:
        job.fault = dict(分類="混雑・容量", 場所="MemoryError")
        job.error = "メモリが足りません。ファイルを分けて出してください。"
        _finish(job, "error")
    except Exception as e:
        log_error(job.tool.id, e)
        job.fault = job.cause(e)
        job.error = "処理中に想定外のエラーが起きました。時刻を管理者に伝えて、サーバーの記録を確認してもらってください。"
        _finish(job, "error")


def _finish(job, state):
    if state != "done":
        job.files = []
        shutil.rmtree(job.outdir, ignore_errors=True)
    shutil.rmtree(job.inp, ignore_errors=True)      # 原本は処理が終わりしだい消す
    shutil.rmtree(job.dir / "unz", ignore_errors=True)
    now = time.time()
    _record(job, state, now)
    job.finished = now
    job.state = state
    if job.id not in JOBS:                          # 処理中に削除された
        shutil.rmtree(job.dir, ignore_errors=True)


def _record(job, state, now):
    try:
        cause = job.fault if state == "error" else job.trouble if state == "done" and job.trouble else {}
        begun = job.started or now
        usage.record(**{"利用者": usage.who(job.owner), "種別": "確認" if job.trial or job.tool.hidden else "変換", "機能": job.tool.id,
                        "設定": usage.settings(job.tool, job.opts), "件数": job.input_count or len(job.order), "形式": job.formats, "合計KB": -(-job.size // 1024),
                        "待ち秒": round(begun - job.created, 1), "処理秒": round(now - begun, 1),
                        "結果": {"done": "一部失敗" if job.failed else "完了", "error": "エラー", "cancelled": "取り消し"}[state],
                        "注意の件数": len(job.warnings), **cause})
    except Exception as e:                      # 記録のために変換を失敗させない
        log_error("利用記録", e)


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
    job.size, job.formats = sum(p.stat().st_size for p in job.order), usage.formats(p.name for p in job.order)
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
            usage.flush()
            usage.purge()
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
    usage.flush()
    shutil.rmtree(RUN, ignore_errors=True)
