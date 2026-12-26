"""AnyCaster — ファイル変換サーバー。"""
import json
import re
import secrets
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as AnyHTTPException
from starlette.requests import ClientDisconnect

from . import config, core, usage
from . import tools as _tools  # noqa: F401  機能の登録

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app):
    core.startup()
    yield
    core.shutdown()


# 閉域ではCDNを読めないため、FastAPI標準の /docs は止めてdocs/api.md にAPIを記載
app = FastAPI(title="AnyCaster", docs_url=None, redoc_url=None, lifespan=lifespan)


class Refused(HTTPException):
    """受け付けられないときの返事。kind と field は利用記録に書く分類と欄。"""
    def __init__(self, status, detail, kind="そのほか", field="", value="", settings=""):
        super().__init__(status, detail)
        self.kind, self.field, self.value, self.settings = kind, field, value, settings


def refused(request, kind, **row):
    usage.record(**{"利用者": usage.who(owner(request)), "種別": "受付前", "結果": "受付不可", "分類": kind, **row})


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.method == "POST":
        n = request.headers.get("content-length", "")
        if not n.isdigit():
            await run_in_threadpool(refused, request, "そのほか", 場所="411")
            return JSONResponse({"detail": "送信サイズが分からないため受け付けられません。"}, 411)
        if int(n) > config.MAX_UPLOAD_MB << 20:
            await run_in_threadpool(refused, request, "上限", 欄="容量", 合計KB=-(-int(n) // 1024), 場所="413")
            return JSONResponse({"detail": f"1回に出せるのは合計{config.MAX_UPLOAD_MB}MBまでです。分けて出してください。"}, 413)
    if request.method in ("POST", "DELETE"):    # httpでは sec-fetch-site が付かないため Origin で確かめる
        origin = request.headers.get("origin")
        hosts = {request.headers.get("host"), request.headers.get("x-forwarded-host")}
        if origin and urlsplit(origin).netloc not in hosts:
            await run_in_threadpool(refused, request, "そのほか", 場所="403")
            return JSONResponse({"detail": "ほかのサイトからの送信は受け付けません。"}, 403)
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    if request.url.path.startswith("/api/"):
        r.headers["Cache-Control"] = "no-store"
    elif request.url.path.startswith("/static/"):     # 入れ替えた後に、古い画面の部品が混ざらないようにする
        r.headers["Cache-Control"] = "no-cache"
    return r


COOKIE = "anycaster_browser"


def owner(request, response=None):
    """ブラウザごとの見分け札(個人の情報は含まない)。ブラウザを閉じると消える。"""
    v = request.cookies.get(COOKIE, "")
    if not re.fullmatch(r"[\w-]{43}", v):
        v = ""
        if response is not None:
            v = secrets.token_urlsafe(32)
            # path を付けないと、ブラウザは呼んだ場所(…/api)の下だけに送る。同じホストのほかのアプリには渡さない
            response.set_cookie(COOKIE, v, path=None, httponly=True, samesite="strict", secure=request.url.scheme == "https")
    return v


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/help")
def help_page():
    return FileResponse(STATIC / "help.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/tools")
def tools():
    return dict(limits=dict(mb=config.MAX_UPLOAD_MB, files=config.MAX_FILES, keep=config.KEEP_MINUTES, log=config.LOG_MONTHS > 0),
                tools=[dict(id=t.id, name=t.name, short=t.short or t.name, group=t.group, summary=t.summary, topic=t.topic, accept=t.accept, fields=t.fields, trial=t.trial, unavailable=t.available())
                       for t in core.TOOLS.values() if not t.hidden])


def is_order(v):
    """[[ファイル, ページ, 回転], ...] の形か。その番号のページがあるかは、変換のときに確かめる。"""
    return isinstance(v, list) and len(v) <= config.MAX_EDIT_PAGES and all(
        isinstance(x, list) and len(x) == 3 and all(type(n) is int and n >= 0 for n in x) and x[2] in (0, 90, 180, 270) for x in v)


def read_options(tool, raw):
    try:
        given = json.loads(raw or "{}")
        assert isinstance(given, dict)
    except (ValueError, AssertionError):
        raise Refused(400, "options は JSON のオブジェクトで指定してください。", "入力")
    known = {f["name"] for f in tool.fields}
    if bad := set(given) - known:
        raise Refused(400, f"知らない指定です: {'、'.join(map(str, bad))}。使えるのは {'、'.join(sorted(known))}", "入力")
    out = {}
    for f in tool.fields:
        v, allowed = given.get(f["name"], f["default"]), [o["value"] for o in f["options"]]
        ok = {"select": lambda: v in allowed, "checks": lambda: isinstance(v, list) and all(x in allowed for x in v),
              "bool": lambda: isinstance(v, bool), "text": lambda: isinstance(v, str) and len(v) <= 200,
              "pages": lambda: is_order(v)}[f["type"]]()
        if not ok:
            raise Refused(400, f"「{f['label']}」({f['name']})の指定が正しくありません。", "入力", f["name"])
        out[f["name"]] = v
    for f in tool.fields:                       # 使わない欄の値では断らない
        if f["check"] and core.used(f, out) and (why := core.problem(f, out)):
            raise Refused(400, f"「{f['label']}」({f['name']})は、{why}", "入力", f["name"], usage.describe(out[f["name"]], True), usage.settings(tool, out))
    return out


@app.post("/api/jobs", status_code=202)
async def create(request: Request, response: Response):
    seen = {}                                   # 断ったときに記録する、分かっている所まで
    try:
        return await accept(request, response, seen)
    except AnyHTTPException as e:
        kind = getattr(e, "kind", "上限" if "Too many files" in str(e.detail) else "そのほか")
        row = {"欄": getattr(e, "field", ""), "入力値": getattr(e, "value", ""), "設定": getattr(e, "settings", ""), "場所": str(e.status_code), **seen}
        if isinstance(e.__cause__, ClientDisconnect):
            row["結果"] = "取り消し"
        await run_in_threadpool(refused, request, kind, **row)
        raise


async def accept(request, response, seen):
    try:
        form = await request.form(max_files=config.MAX_FILES + 1, max_fields=20)
    except ClientDisconnect as e:               # 送信の途中でやめた。異常ではないので、エラーとしては扱わない
        raise Refused(400, "送信が途中で終わりました。") from e
    try:
        tool = core.TOOLS.get(str(form.get("tool")))
        if not tool:
            raise Refused(404, "その機能はありません。")
        ups = [u for u in form.getlist("files") if hasattr(u, "filename") and u.filename]
        seen.update({"機能": tool.id, "件数": len(ups), "形式": usage.formats(u.filename for u in ups), "合計KB": -(-sum(u.size or 0 for u in ups) // 1024)})
        if why := tool.available():
            raise Refused(503, why)
        opts = read_options(tool, form.get("options"))
        seen["設定"] = usage.settings(tool, opts)
        if not ups:
            raise Refused(400, "ファイルを選んでください。", "入力")
        trial = form.get("trial") == "1"
        if trial:
            if tool.trial is None or any(opts[k] not in v for k, v in tool.trial.items()):
                raise Refused(400, "この変換と指定では、変換後を先に確かめられません。", "入力")
            if len(ups) != 1 or ups[0].filename.lower().endswith(".zip"):
                raise Refused(400, "変換後を先に確かめられるのは、ZIPではないファイル1件だけです。", "入力")
        if sum(j.state in ("waiting", "running") for j in core.JOBS.values()) >= config.MAX_QUEUE:
            raise Refused(503, "混み合っています。少し待ってから出してください。", "混雑・容量")
        if shutil.disk_usage(core.RUN).free < (config.MAX_UPLOAD_MB * 4) << 20:
            raise Refused(507, "サーバーの空き容量が足りません。管理者に連絡してください。", "混雑・容量")
        job = core.Job(tool, opts, owner(request, response), trial)
        job.title = core.safe_name(ups[0].filename) + (f" ほか{len(ups) - 1}件" if len(ups) > 1 else "")

        def save():
            used = {}
            for u in ups:
                name = core.safe_name(u.filename)
                n = used[name.lower()] = used.get(name.lower(), 0) + 1
                dst = job.inp / name if n == 1 else core.unique_path(job.inp, f"{Path(name).stem}_{n}{Path(name).suffix}")
                if dst.exists():
                    dst = core.unique_path(job.inp, name)
                with open(dst, "wb") as w:
                    shutil.copyfileobj(u.file, w, 1 << 20)
                job.order.append(dst)
        try:
            await run_in_threadpool(save)
        except OSError:
            core.delete(job)
            raise Refused(507, "ファイルを保存できませんでした。管理者に連絡してください。", "混雑・容量")
        core.submit(job)
        return job.public()
    finally:
        await form.close()


@app.post("/api/blocked", status_code=204)
async def blocked(request: Request):
    """画面が送信前に止めた、入力の間違いと上限の超過を記録する。登録してある名前だけを受け付け、値は書いてよい形に直す。"""
    if int(request.headers["content-length"]) > 2048:
        raise HTTPException(413, "大きすぎます。")
    try:
        d = json.loads(await request.body())
        assert isinstance(d, dict)
    except (ValueError, AssertionError, ClientDisconnect):
        raise HTTPException(400, "JSON のオブジェクトで指定してください。")
    tool, row = core.TOOLS.get(str(d.get("tool"))), {"場所": "画面"}
    if tool:
        row["機能"] = tool.id
    if d.get("limit") in ("容量", "件数"):
        n, kb = d.get("count"), d.get("kb")
        if not all(type(v) is int and 0 <= v < 1 << 40 for v in (n, kb)):
            raise HTTPException(400, "count と kb は数字で指定してください。")
        row.update({"欄": d["limit"], "件数": n, "合計KB": kb})
        kind = "上限"
    else:
        f = next((f for f in tool.fields if f["name"] == d.get("field") and f["check"]), None) if tool else None
        if not f or not isinstance(d.get("value"), str):
            raise HTTPException(400, "その欄はありません。")
        row.update({"欄": f["name"], "入力値": usage.describe(d["value"], True)})
        kind = "入力"
    await run_in_threadpool(refused, request, kind, **row)


@app.get("/api/state")
def state(request: Request, response: Response):
    """自分(このブラウザ)の受付と、全体の混み具合(件数だけ)。"""
    return dict(mine=core.mine(owner(request, response)), queue=core.load_status())


def get(request, job_id):
    """ほかのブラウザの受付は「ない」のと同じ返事にする。"""
    job, me = core.JOBS.get(job_id), owner(request)
    if not job or not me or not secrets.compare_digest(job.owner, me):
        raise HTTPException(404, "この受付は期限切れか、削除されています。")
    return job


@app.get("/api/jobs/{job_id}")
def status(request: Request, job_id: str):
    return get(request, job_id).public()


@app.delete("/api/jobs/{job_id}", status_code=204)
def remove(request: Request, job_id: str):
    core.delete(get(request, job_id))


@app.post("/api/jobs/{job_id}/received")
def received(request: Request, job_id: str):
    """ブラウザが受け取り終えた合図。サーバーから結果を消す。"""
    job = get(request, job_id)
    if job.state == "done":
        core.received(job)
    return job.public()


def send(path, name):
    return FileResponse(path, media_type="application/octet-stream",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@app.get("/api/jobs/{job_id}/download")
def download(request: Request, job_id: str):
    """1つならそのまま、複数ならZIPで返す。"""
    job = get(request, job_id)
    if job.state != "done":
        raise HTTPException(409, "まだ受け取れません。")
    if len(job.files) == 1:
        return send(job.files[0], job.files[0].name)
    at = time.strftime("%Y%m%d_%H%M%S", time.localtime(job.finished))     # 変換が終わった日時
    return send(job.dir / "all.zip", f"{job.tool.id}_{len(job.files)}files_{at}.zip")


@app.get("/api/jobs/{job_id}/pages/{index}")
def page(request: Request, job_id: str, index: int):
    """並べ替えの画面に出す、ページの縮小画像。"""
    job = get(request, job_id)
    if not job.tool.hidden or job.state != "done" or not 0 <= index < len(job.files):
        raise HTTPException(404, "そのページはありません。")
    return FileResponse(job.files[index], media_type="image/jpeg")


@app.get("/api/jobs/{job_id}/files/{index}")
def one(request: Request, job_id: str, index: int):
    job = get(request, job_id)
    if job.state != "done" or not 0 <= index < len(job.files):
        raise HTTPException(404, "そのファイルはありません。")
    return send(job.files[index], job.files[index].name)
