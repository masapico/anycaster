"""python tests/test_all.py で実行。サーバーを起動せずに全機能をHTTP経由と同じ経路で試験する。
後ろに main、new(表データ、PDF、Markdown、表記、Office)、usage(入力の確かめと利用記録)、ocr のどれかを付けると、その部分だけを試験する。"""
import csv, datetime as dt, io, json, os, sys, tempfile, time, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
WORK = Path(tempfile.mkdtemp())
os.environ["ANYCASTER_WORK"] = str(WORK)
LOGS = Path(tempfile.mkdtemp())       # 利用記録。使っているサーバーの記録に混ぜない
os.environ.update(ANYCASTER_LOG_DIR=str(LOGS), ANYCASTER_LOG_MONTHS="12")
import openpyxl
from fastapi.testclient import TestClient
from app.main import app
from app import config, core, usage
import contextlib, shutil, threading
log = io.StringIO()

N = 0
def ok(cond, what):
    global N
    if not cond:
        raise SystemExit("NG: " + what)
    N += 1
    print("ok", what)

def run(c, tool, files, **opts):
    r = c.post("/api/jobs", data=dict(tool=tool, options=json.dumps(opts)), files=[("files", f) for f in files])
    if r.status_code != 202:
        return r.json(), {}
    j = r.json()
    while j["state"] in ("waiting", "running"):
        time.sleep(.05)
        j = c.get("/api/jobs/" + j["id"]).json()
    out = {f["name"]: c.get(f"/api/jobs/{j['id']}/files/{i}").content for i, f in enumerate(j["files"])}
    return j, out

rows = lambda b, e="utf-8-sig": list(csv.reader(io.StringIO(b.decode(e))))
def sheet(b, n=0): return [[x for x in r] for r in openpyxl.load_workbook(io.BytesIO(b)).worksheets[n].iter_rows(values_only=True)]

def test_main(c):
    # ---- XML ----
    order = lambda n, items, extra="": f'<?xml version="1.0" encoding="Shift_JIS"?><注文 番号="{n:05}"><顧客><氏名>髙橋㈱①</氏名></顧客>{extra}<明細一覧>{items}</明細一覧></注文>'.encode("cp932")
    it = lambda code, q, more="": f"<明細><品番>{code}</品番><数量>{q}</数量>{more}</明細>"
    xs = [("a.xml", order(1, it("0012", 3) + it("0013", 5, "<備考>至急</備考>"))), ("b.xml", order(2, it("=1+1", 1))), ("bad.xml", b"<a><b></a>")]
    j, o = run(c, "xml", xs, format="both")
    t = sheet(o["XML一覧.xlsx"])
    ok(t[0] == ["元ファイル", "注文@番号" if "注文@番号" in t[0] else "@番号", "氏名", "品番", "数量", "備考"], f"XML 見出し {t[0]}")
    ok([r[3] for r in t[1:]] == ["0012", "0013", "=1+1"], "XML 明細が行になり先頭0と=が残る")
    ok(t[1][2] == "髙橋㈱①" and t[1][1] == "00001", "XML Shift_JIS拡張文字と親の番号")
    ok(any("bad.xml" in w for w in j["warnings"]) and sheet(o["XML一覧.xlsx"], 1)[1][0] == "bad.xml", "XML 壊れたファイルを報告")
    cell = openpyxl.load_workbook(io.BytesIO(o["XML一覧.xlsx"])).worksheets[0]["D4"]
    ok(cell.data_type == "s", "XML =始まりが式にならない")
    j, o = run(c, "xml", [("t.xml", "<r><p><名>甲</名><電話>1</電話></p><p><名>乙</名><電話>2</電話><電話>3</電話></p></r>".encode())], format="csv", source=False)
    ok(rows(o["XML一覧.csv"]) == [["名", "電話[1]", "電話[2]"], ["甲", "1", ""], ["乙", "2", "3"]], "XML くり返し項目の列がずれない")
    j, o = run(c, "xml", [("t.xml", "<r><p><名>乙</名><電話>2</電話><電話>3</電話></p></r>".encode())], format="csv", source=False, record="*", repeat="join")
    ok(rows(o["XML一覧.csv"])[1] == ["乙", "2\n3"], "XML 1ファイル1行・まとめる")
    j, _ = run(c, "xml", xs[:1], record="ない"); ok(j["state"] == "error" and "明細" in j["error"], "XML 要素名の間違いに候補を出す")
    bomb = b'<!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/passwd">]><a><b>&x;</b></a>'
    j, o = run(c, "xml", [("x.xml", bomb)], format="csv"); ok(b"root:" not in b"".join(o.values()), "XML 外部実体を読まない")
    many = [(f"{i:05}.xml", order(i, it(str(i), 1) * 2)) for i in range(3000)]
    s = time.time(); j, o = run(c, "xml", many); sec = time.time() - s
    ok(len(sheet(o["XML一覧.xlsx"])) == 6001, f"XML 3000ファイル {sec:.1f}秒")
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as q: q.writestr("../../evil.xml", "<a><b>1</b></a>"); q.writestr("memo.doc", "x")
    j, o = run(c, "xml", [("z.zip", z.getvalue())], format="csv"); ok(j["state"] == "done" and "memo.doc" in j["warnings"][0], "ZIP 危険なパスを無害化し対象外を報告")
    # ---- 文字コード ----
    src = "品名,数量\r\n髙島～テスト①,1\r\n"
    for e in ("cp932", "utf-8", "utf-8-sig", "utf-16"):
        j, o = run(c, "encoding", [("a.csv", src.encode(e))], to="utf-8"); ok(o["a.csv"] == src.encode(), f"文字コード {e} 自動判定")
    e = "これは日本語の文章です。検索と変換。"
    for k in ("euc_jp", "iso2022_jp"):
        j, o = run(c, "encoding", [("a.txt", e.encode(k))]); ok(o["a.txt"].decode() == e, f"文字コード {k} 自動判定")
    j, o = run(c, "encoding", [("a.txt", "1\n〜−\n".encode())], to="cp932", newline="crlf"); ok(o["a.txt"] == "1\r\n～－\r\n".encode("cp932"), "波ダッシュを置換しCRLF化")
    j, _ = run(c, "encoding", [("a.txt", "あ\n😀한".encode())], to="cp932"); ok(j["state"] == "error" and any("U+1F600" in w and "2行目" in w for w in j["warnings"]), "変換できない文字は止めて場所を報告")
    j, o = run(c, "encoding", [("a.txt", "😀".encode())], to="cp932", missing="ref"); ok(o["a.txt"] == b"&#x1F600;", "参照の形で残す")
    j, o = run(c, "encoding", [("a.xml", '<?xml version="1.0" encoding="Shift_JIS"?><a>表</a>'.encode("cp932"))]); ok(b'encoding="UTF-8"' in o["a.xml"], "XML宣言も更新")
    # ---- 失われる文字 ----
    enc = lambda t, **o: run(c, "encoding", [("a.txt", t.encode())], **o)
    j, o = enc("葛\U000e0100城\n𠮷", to="cp932", missing="geta"); got = j["lost"]
    ok(o["a.txt"].decode("cp932") == "葛城\n〓" and [(x["kind"], x["line"], x["to"], x["file"]) for x in got["items"]] == [("異体字", 1, "葛", "a.txt"), ("そのほか", 2, "〓", "a.txt")] and got["count"] == 2, f"異体字は元の字にし、失われた字と場所を返す {got}")
    ok(c.post(f"/api/jobs/{j['id']}/received").json()["lost"] is None, "受け取ると、失われた文字の一覧も消える")
    j, o = enc("葛\U000e0100", to="cp932", missing="ref"); ok(o["a.txt"].decode("cp932") == "葛&#xE0100;", "参照の形なら字形の指定も残す")
    j, _ = enc("葛\U000e0100", to="cp932"); ok(j["state"] == "error" and j["lost"]["items"][0]["to"] is None, "既定では、字形が失われるときも止める")
    j, o = enc("か\u3099、は\u309a", to="cp932"); ok(o["a.txt"].decode("cp932") == "が、ぱ" and not j["lost"], "分かれた濁点は合成する")
    j, o = enc("👨\u200d👩\u200d👧!", to="cp932", missing="geta"); ok(o["a.txt"].decode("cp932") == "〓!" and j["lost"]["items"][0]["kind"] == "絵文字", "つながった絵文字は1字と数える")
    j, o = enc("a\n\u3099", to="cp932", missing="geta"); ok(j["lost"]["items"][0]["line"] == 2, "行の頭の濁点でも行を数え違えない")
    for k in ("cp932", "utf-8"):
        j, o = enc("\ue000", to=k); ok(o["a.txt"].decode(k) == "\ue000" and any("外字が1か所" in w for w in j["warnings"]) and not j["lost"], f"外字は残して知らせる {k}")
    j, o = enc("𠮷葛\U000e0100", to="utf-8"); ok(o["a.txt"].decode() == "𠮷葛\U000e0100" and not j["lost"] and not j["warnings"], "UTF-8では何も失わない")
    j, o = enc("—¥", to="iso2022_jp"); ok(not j["lost"] and "―" in o["a.txt"].decode("iso2022_jp"), "JIS 似た横線に替える")
    j, _ = enc("𠮷" * 60 + "😀", to="cp932", missing="geta"); ok(j["lost"]["count"] == 61 and len(j["lost"]["items"]) == 51, "一覧は種類ごとに50件まで")
    j, o = run(c, "table", [("a.csv", "名\n𠮷\n".encode())], to="csv", encoding="cp932"); ok(j["state"] == "done" and j["lost"]["items"][0]["line"] == 2 and j["preview"]["rows"] == [["〓"]], "CSVを作る変換は、結果を出して知らせ、プレビューも結果に合わせる")
    # ---- EUC-JP は選べないが、読めて、そのまま返せる ----
    ok(not any(x["value"] == "euc_jp" for t in c.get("/api/tools").json()["tools"] for f in t["fields"] for x in f["options"]), "EUC-JPは選択肢にない")
    ok(c.post("/api/jobs", data=dict(tool="encoding", options='{"to":"euc_jp"}'), files=[("files", ("a.txt", b"a"))]).status_code == 400, "EUC-JPの指定は断る")
    j, o = run(c, "normalize", [("a.txt", "これは日本語の文章です。１２".encode("euc_jp"))]); ok(o["a.txt"].decode("euc_jp") == "これは日本語の文章です。12", "EUC-JPのファイルは、そのまま返せる")
    from app.textio import encode_text
    ok(encode_text("—¥￠", "euc_jp")[0].decode("euc_jp") == "―￥\u00a2", "EUC-JP ¥を\\にしない")
    # ---- ヘルプ ----
    import re
    page, js = c.get("/help").text, "".join(c.get("/static/" + n).text for n in ("help.js", "slips.js"))
    ids, tops = set(re.findall(r'id="(\w+)"', page)), set(re.findall(r"^  (\w+): \{ to:", js, re.M))
    ok(set(re.findall(r'(?:to: |helpLink\()"(\w+)"', js)) | set(re.findall(r'href="#(\w+)"', page)) <= ids, "ヘルプのリンク先がすべてある")
    ts = c.get("/api/tools").json()["tools"]
    ok({x["topic"] for t in ts for x in [t, *t["fields"]]} - {""} == tops, "説明のない用語も、使われない説明もない")
    ok(all(t["name"] in page for t in ts), "ヘルプに全部の変換がある")
    # ---- サブパス(/anycaster/ など)に置いても動くよう、画面からの参照は相対にする ----
    ui = {p.name: p.read_text("utf-8") for p in config.BASE.glob("app/static/*") if p.suffix in (".html", ".js", ".css")}
    ok(not [(n, m) for n, s in ui.items() for m in re.findall(r"""(?:["'`]|url\()/(?:api|static|help)\b""", s)], "画面に / で始まる参照がない")
    for u in ("/", "/help"):
        r = c.get("/" + re.search(r'rel="icon" href="([^"]+)"', c.get(u).text)[1])
        ok(r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml"), f"アイコンが出る {u}")
    j, _ = run(c, "encoding", [("a.dat", bytes(range(256)) * 9)]); ok(j["state"] == "error", "バイナリは変換しない")
    # ---- Excel ----
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "実績"
    ws["B2"] = "2026年度 部署別実績表"; ws.merge_cells("B2:H2")
    ws["B4"], ws["C4"], ws["D4"], ws["F4"], ws["H4"] = "部署", "社員番号", "4月", "5月", "入社日"
    for m in ("B4:B5", "C4:C5", "D4:E4", "F4:G4", "H4:H5"): ws.merge_cells(m)
    for a, v in zip(("D5", "E5", "F5", "G5"), ("計画", "実績") * 2): ws[a] = v
    data = [("営業部", 123, 10, 9.5, .1 + .2, 1e-7), (None, 45, 1, 2, 3, 4), ("総務部", 7, 5, 6, "1,000\n(税込)", None)]
    for i, (a, *r) in enumerate(data):
        ws.cell(6 + i, 2, a)
        for k, v in enumerate(r): ws.cell(6 + i, 3 + k, v)
        ws.cell(6 + i, 3).number_format = "00000"; ws.cell(6 + i, 8, dt.datetime(2020, 4, 1 + i))
    ws.merge_cells("B6:B7"); ws["B10"] = "合計"; ws["D10"] = "=SUM(D6:D8)"
    ws2 = wb.create_sheet("控え"); ws2.sheet_state = "hidden"; ws2.append(["a", "b"]); ws2.append([1, 2])
    b = io.BytesIO(); wb.save(b)
    j, o = run(c, "excel", [("実績.xlsx", b.getvalue())])
    t = rows(o["実績_実績.csv"])
    ok(t[0] == ["部署", "社員番号", "4月_計画", "4月_実績", "5月_計画", "5月_実績", "入社日"], f"Excel 2段見出し {t[0]}")
    ok(t[1] == ["営業部", "00123", "10", "9.5", "0.3", "0.0000001", "2020-04-01"], f"Excel 値の整形 {t[1]}")
    ok(t[2][0] == "営業部" and t[3][5 - 1] == "1,000 (税込)" and len(t) == 5, "Excel 結合の補完・改行除去・空行除去")
    w = " ".join(j["warnings"]); ok(all(k in w for k in ("計算結果が保存されていない式が1", "見えないシート", "合計", "2026年度")), "Excel 未計算の式・非表示・合計・タイトルを報告")
    j, o = run(c, "excel", [("実績.xlsx", b.getvalue())], hidden=False, header="4-5"); ok(list(o) == ["実績_実績.csv"] or list(o) == ["実績.csv"], "Excel 非表示を除く")
    wide = openpyxl.Workbook(); ws = wide.active; ws["A1"] = "品目"; ws.merge_cells("A1:A2")
    for m in range(12):
        a = 2 + m * 3; ws.cell(1, a, f"{m + 1}月"); ws.merge_cells(start_row=1, end_row=1, start_column=a, end_column=a + 2)
        for k, h in enumerate(("計画", "実績", "差異")): ws.cell(2, a + k, h); ws.cell(3, a + k, m * 3 + k)
    ws["A3"] = "鋼材"; b2 = io.BytesIO(); wide.save(b2)
    j, o = run(c, "excel", [("w.xlsx", b2.getvalue())]); ok(rows(o["w.csv"])[0][:4] == ["品目", "1月_計画", "1月_実績", "1月_差異"], "Excel 横に長い2段見出し")
    j, _ = run(c, "excel", [("p.xlsx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 600)]); ok("保護" in j["error"], "Excel パスワード付きの案内")
    # ---- 受付 ----
    ok(run(c, "excel", [("a.txt", b"x")])[0]["state"] == "error", "対象外の形式")
    ok(c.post("/api/jobs", data=dict(tool="xml", options='{"zzz":1}'), files=[("files", ("a.xml", b"<a/>"))]).status_code == 400, "知らない指定を拒否")
    ok(c.get("/api/jobs/xxxx/download").status_code == 404, "知らない受付番号")
    one = [("files", ("極秘の名前.xml", b"<a><b>1</b></a>"))]
    ok(c.post("/api/jobs", data=dict(tool="xml"), files=one, headers={"origin": "http://evil.example"}).status_code == 403, "他サイトからの送信を拒否")
    import asyncio
    async def cut():        # 送信の途中で切れた状態を作る
        said = iter([dict(type="http.request", body=b"--x\r\n", more_body=True), dict(type="http.disconnect")])
        async def receive(): return next(said, dict(type="http.disconnect"))
        async def send(m): pass
        await app(dict(type="http", http_version="1.1", method="POST", path="/api/jobs", raw_path=b"/api/jobs", query_string=b"", root_path="", scheme="http", server=("t", 80), client=("t", 1),
                       headers=[(b"content-type", b"multipart/form-data; boundary=x"), (b"content-length", b"999")]), receive, send)
    n = len(core.JOBS); asyncio.run(cut()); ok(len(core.JOBS) == n, "送信を途中でやめても例外にならない")
    # ---- ブラウザごとの分離 ----
    other = TestClient(app); other.get("/api/state")
    card = TestClient(app).get("/api/state").headers["set-cookie"].lower()
    ok("httponly" in card, "見分け札はスクリプトから読めない")
    ok("path=" not in card, "見分け札を、同じホストのほかのアプリに渡さない")
    j, _ = run(c, "xml", [("極秘の名前.xml", b"<a><b>1</b></a>")])
    u = "/api/jobs/" + j["id"]
    ok(j["id"] in [x["id"] for x in c.get("/api/state").json()["mine"]], "自分の受付は見える")
    ok(other.get("/api/state").json()["mine"] == [] and "極秘" not in other.get("/api/state").text, "ほかのブラウザには一覧に出ない")
    ok([r.status_code for r in (other.get(u), other.get(u + "/download"), other.get(u + "/files/0"), other.post(u + "/received"), other.delete(u), TestClient(app).get(u))] == [404] * 6, "番号を知っていても見る・受け取る・消すができない")
    ok(c.get(u + "/download").status_code == 200, "本人は受け取れる")
    j2, _ = run(c, "encoding", [("a.csv", b"a"), ("b.csv", b"b")])
    r, at = c.get(f"/api/jobs/{j2['id']}/download"), time.strftime("%Y%m%d_%H%M%S", time.localtime(j2["finished"]))
    ok(f"encoding_2files_{at}.zip" in r.headers["content-disposition"] and zipfile.ZipFile(io.BytesIO(r.content)).namelist() == ["a.csv", "b.csv"], "ZIPの名前に変換日時が付く")
    # ---- 混み具合 ----
    gate, started = threading.Event(), threading.Event()
    class Slow(core.Tool):
        id, name, accept, queue = "slow", "試験", (".txt",), "heavy"
        def run(self, ctx, files, opts):
            started.set(); gate.wait(20); ctx.progress(1, 1); ctx.out("a.txt").write_text("x"); ctx.summary = "ok"
    core.TOOLS["slow"] = Slow()
    mk = lambda who: who.post("/api/jobs", data=dict(tool="slow"), files=[("files", ("秘密.txt", b"x"))]).json()
    j1, j2, j3 = mk(other), mk(other), mk(c); started.wait(5)
    st = c.get("/api/state").json()
    ok(st["queue"][0] == dict(name="文字の読み取り", running=1, waiting=2), f"全体の件数が見える {st['queue'][0]}")
    ok([x for x in st["mine"] if x["id"] == j3["id"]][0]["ahead"] == 2 and "秘密" not in json.dumps(st["queue"], ensure_ascii=False), "自分の前の件数だけ分かる")
    ok(other.delete("/api/jobs/" + j2["id"]).status_code == 204 and c.get("/api/state").json()["queue"][0]["waiting"] == 1, "取り消すと待ちが減る")
    other.delete("/api/jobs/" + j1["id"]); gate.set()
    while c.get("/api/jobs/" + j3["id"]).json()["state"] != "done": time.sleep(.05)
    core.sweep(); ok(not (core.RUN / j1["id"]).exists() and not (core.RUN / j2["id"]).exists(), "処理中に取り消した分も消える")
    # ---- 破棄 ----
    ok(not (core.RUN / j["id"] / "in").exists(), "預けたファイルは変換後すぐ消える")
    ok(c.post(u + "/received").json()["state"] == "received" and not (core.RUN / j["id"]).exists() and c.get(u + "/download").status_code == 409, "受け取ると結果も消える")
    j, _ = run(c, "xml", [("極秘の名前.xml", b"<a><b>1</b></a>")]); core.JOBS[j["id"]].finished -= config.KEEP_MINUTES * 60 + 1
    core.sweep(); ok(not (core.RUN / j["id"]).exists() and c.get("/api/jobs/" + j["id"]).status_code == 404, "受け取らなくても期限で消える")
    run(c, "excel", [("極秘の名前.xlsx", b"broken")]); ok("BadZipFile" in log.getvalue() and "極秘" not in log.getvalue(), "ログにファイル名が残らない")
    for x in c.get("/api/state").json()["mine"]: c.delete("/api/jobs/" + x["id"])
    core.sweep(); ok([p for p in core.RUN.rglob("*") if p.is_file()] == [], "全部消すと一時フォルダに何も残らない")

def test_new(c):
    # ---- 書き出しの設定と、変換する前の確認 ----
    def send(tool, name, data, trial=None, n=1, **opts):
        r = c.post("/api/jobs", data=dict(tool=tool, options=json.dumps(opts), **({"trial": trial} if trial else {})), files=[("files", (name, data))] * n)
        j = r.json()
        while r.status_code == 202 and j["state"] in ("waiting", "running"):
            time.sleep(.02); j = c.get("/api/jobs/" + j["id"]).json()
        return r.status_code, j
    q = 'a,b\r\n"1,2",\r\n"x""y","p\nq"\r\n'.encode()
    j, o = run(c, "table", [("q.csv", q)], to="csv", encoding="utf-8"); ok(o["q.csv"] == q, "囲み方 既定では、必要な値だけ囲む")
    j, o = run(c, "table", [("q.csv", q)], to="csv", encoding="utf-8", quote="all"); ok(o["q.csv"] == b'"a","b"\r\n"1,2",""\r\n"x""y","p\nq"\r\n', "囲み方 見出しも空欄もすべて囲む")
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "一"
    for r in (["番号", "名"], [12, "𠮷"], [3, "a\tb"]): ws.append(r)
    ws["A2"].number_format = "00000"; b = io.BytesIO(); wb.save(b); book = b.getvalue()
    opts = dict(delimiter="tab", quote="all", encoding="cp932", trim=False)
    j, o = run(c, "excel", [("e.xlsx", book)], **opts)
    ok(o["e.tsv"].decode("cp932") == '"番号"\t"名"\r\n"00012"\t"〓"\r\n"3"\t"a\tb"\r\n', "Excel タブ区切りにして、すべて囲む")
    ok(j["raw"] == dict(name="e.tsv", encoding="Shift_JIS", delimiter="tab", text=o["e.tsv"].decode("cp932").replace("\r\n", "\n").rstrip("\n"), more=False), f"書き出した文字の冒頭が、結果と同じ {j['raw']}")
    code, t = send("excel", "e.xlsx", book, "1", **opts)
    ok(code == 202 and t["raw"] == j["raw"] and t["lost"] and all(x["id"] != t["id"] for x in c.get("/api/state").json()["mine"]), "先に確かめた内容が結果と同じで、一覧に出ない")
    d = core.JOBS[t["id"]].dir; c.delete("/api/jobs/" + t["id"]); ok(not d.exists() and c.get("/api/jobs/" + t["id"]).status_code == 404, "確かめた後に消える")
    ok(c.post(f"/api/jobs/{j['id']}/received").json()["raw"] is None, "受け取ると、書き出した文字の冒頭も消える")
    ok([send("excel", "e.xlsx", book, "1", 2)[0], send("excel", "e.zip", book, "1")[0], send("table", "q.csv", q, "1", to="xlsx")[0], send("encoding", "q.csv", q, "1")[0]] == [400] * 4, "先に確かめられないものは断る")
    code, t = send("table", "q.csv", "".join(f"{i}\n" for i in range(50)).encode(), "1", to="csv"); ok(t["raw"]["text"].count("\n") == 9 and t["raw"]["more"], "書き出した文字は10行まで")
    _, t = send("table", "q.csv", "あ,い\n1,2\n".encode(), "1", to="csv"); ok(t["raw"]["text"] == "あ,い\n1,2", "BOMは表示に混ざらない")
    # ---- 中身を見る ----
    peek = lambda name, data, **o: send("peek", name, data, **o)[1]
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "表"
    ws["A1"], ws["B4"], ws["C4"] = "題", 123, dt.date(2026, 4, 1); ws["B4"].number_format = "00000"
    h = wb.create_sheet("隠"); h.sheet_state = "hidden"; wb.create_sheet("空")
    for r in range(1, 11): h.cell(r, 12, r)
    k = wb.create_sheet("大")
    for r in range(1, 12): k.cell(r, 13 if r == 1 else 1, "x" * 100)
    b = io.BytesIO(); wb.save(b); j = peek("p.xlsx", b.getvalue()); s = j["preview"]["sheets"]
    ok(s[0]["rows"] == [["題", "", ""], ["", "", ""], ["", "", ""], ["", "00123", "2026-04-01"]] and not s[0]["more_rows"], f"中身 空の行を残し、番号と日付は変換と同じ {s[0]}")
    ok([x["name"] for x in s] == ["表", "隠", "空", "大"] and [x["hidden"] for x in s] == [False, True, False, False] and s[2]["rows"] == [], "中身 シートごと、非表示、空")
    ok((len(s[1]["rows"]), len(s[1]["rows"][0]), s[1]["more_rows"], s[1]["more_cols"]) == (10, 12, False, False) and s[3]["more_rows"] and s[3]["more_cols"] and len(s[3]["rows"][1][0]) == 80, "中身 10行12列80字まで。続きがあれば分かる")
    ok(j["files"] == [] and all(t["id"] != "peek" for t in c.get("/api/tools").json()["tools"]) and all(x["id"] != j["id"] for x in c.get("/api/state").json()["mine"]), "中身 一覧に出さない")
    ok("保護" in peek("鍵.xlsx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 600)["error"] and all("開けません" in peek(n, b"zzz")["error"] for n in ("壊.xlsx", "壊.xls")), "中身 保護と破損を知らせる")
    from app.tools import b_peek
    from unittest.mock import patch
    with patch.object(b_peek, "check", lambda p: "xls"), patch.object(b_peek, "load", lambda p: [("S", True, {(1, 1): "v", (20, 0): "z"}, [], set(), set(), 0)]):
        s = b_peek.read_excel(Path("a.xls"))["sheets"][0]; ok(s["rows"][1] == ["", "v"] and len(s["rows"]) == 10 and s["more_rows"] and s["hidden"], "中身 xls の取り出し")
    text = "名前,値\n\n髙橋,1\n"
    for e, name in (("cp932", "Shift_JIS"), ("utf-8", "UTF-8"), ("utf-16", "UTF-16"), ("utf-8-sig", "UTF-8(BOM付き)")):
        p = peek("a.csv", text.encode(e))["preview"]; ok(p["encoding"] == name and p["sheets"][0]["rows"] == [["名前", "値"], ["", ""], ["髙橋", "1"]], f"中身 CSV {name}")
    ok(peek("a.tsv", b"a,b\tc\n")["preview"]["sheets"][0]["rows"] == [["a,b", "c"]] and peek("a.csv", b"\n")["preview"]["sheets"][0]["rows"] == [], "中身 TSVと、空のCSV")
    for e in ("cp932", "utf-8", "utf-16", "utf-16-le", "iso2022_jp"):
        long = ("氏名の漢字𠮷" if e.startswith("utf") else "氏名の漢字") * 9
        for src in (f"見出し,b\n{long}", long)[:1 if e == "utf-16-le" else 2]:      # BOMも半角もないUTF-16は、もともと判定できない
            data = src.encode(e); got = [peek("a.csv", data[:len(data) - n], cut=True) for n in range(1, 5)]
            ok(all(j["state"] == "done" and j["preview"]["sheets"][0]["rows"][0][0] == ("見出し" if "見出し" in src else long)[:len(j["preview"]["sheets"][0]["rows"][0][0])] and j["preview"]["sheets"][0]["more_rows"] for j in got), f"中身 {e} が文字の途中で切れても読める")
    ok(peek("a.csv", b'a,b\n1,"x\ny', cut=True)["preview"]["sheets"][0]["rows"][1] == ["1", "x\n"], "中身 囲みの途中で切れても読める")
    ok(send("peek", "a.csv", b"a", n=2)[1]["state"] == "error", "中身 1件ずつ")
    for i in list(core.JOBS): c.delete("/api/jobs/" + i)

    # ---- 表データ ----
    src = "番号,長い番号,数\r\n00123,12345678901234567890,1.50\r\n00004,1,2\r\n"
    j, o = run(c, "table", [("a.csv", src.encode("cp932"))])
    ok(sheet(o["a.xlsx"])[1] == ["00123", "12345678901234567890", "1.50"], "表 CSV→Excel 先頭0と長い番号が残る")
    j, x = run(c, "table", [("a.xlsx", o["a.xlsx"])], to="csv"); ok(x["a.csv"].decode("utf-8-sig") == src, "表 Excel→CSV で元に戻る")
    j, o = run(c, "table", [("a.csv", src.encode())], numbers=True)
    ok(sheet(o["a.xlsx"])[1] == ["00123", "12345678901234567890", 1.5], "表 数値にしても番号は文字のまま")
    j, o = run(c, "table", [("a.csv", src.encode())], to="json", numbers=True)
    ok(json.loads(o["a.json"])[0] == {"番号": "00123", "長い番号": "12345678901234567890", "数": 1.5}, "表 CSV→JSON")
    big = '[{"id": 12345678901234567890, "x": 0.1000000000000000055, "住所": {"市": "津", "番": [1, 2]}}, {"id": 2, "住所": null, "ok": true}]'
    j, o = run(c, "table", [("a.json", big.encode())], to="jsonl")
    ok(o["a.jsonl"].decode().split("\n")[0] == big[1:big.index("}}") + 2], "表 JSON→JSON Lines で桁と入れ子が残る")
    j, x = run(c, "table", [("a.jsonl", o["a.jsonl"])], to="csv", encoding="utf-8")
    ok(rows(x["a.csv"]) == [["id", "x", "住所.市", "住所.番", "住所", "ok"], ["12345678901234567890", "0.1000000000000000055", "津", "[1, 2]", "", ""], ["2", "", "", "", "", "true"]], f"表 入れ子を列に開く {rows(x['a.csv'])}")
    j, o = run(c, "table", [("a.json", big.encode())]); ok(sheet(o["a.xlsx"])[1][0] == "12345678901234567890" and sheet(o["a.xlsx"])[2][0] == 2, "表 JSONの数字は数値、長すぎるものは文字")
    j, o = run(c, "table", [("a.json", '{"total": 1, "data": [{"a": 1}]}'.encode())], to="tsv"); ok(rows(o["a.tsv"]) == [["a"], ["1"]] and "total" in j["warnings"][0], "表 外側の項目を落としたら知らせる")
    j, o = run(c, "table", [("b.csv", b"a,b\n1,2\n"), ("a.tsv", b"a\tb\n3,\t4\n")], merge=True)
    ok(openpyxl.load_workbook(io.BytesIO(o["まとめ.xlsx"])).sheetnames == ["b", "a"] and sheet(o["まとめ.xlsx"], 1)[1] == ["3,", "4"], "表 出した順に1つのExcelへ")
    j, o = run(c, "table", [("a.csv", b"a,a,\n1,2,3\n")], to="json"); ok(json.loads(o["a.json"]) == [{"a": "1", "a_2": "2", "列3": "3"}], "表 重複や空の見出しで値を失わない")
    j, _ = run(c, "table", [("a.json", b'[{"a": 1},\n{"a": }]')]); ok("2行目" in j["error"], "表 壊れたJSONの場所を知らせる")
    j, _ = run(c, "table", [("a.json", b"[" * 100000)]); ok(j["state"] == "error" and "想定外" not in j["error"], "表 深すぎる入れ子")
    j, _ = run(c, "table", [("a.csv", b'a,b\n1,"2\n3,4\n')]); ok(j["state"] == "error" and "行目" in j["error"], "表 閉じていない引用符で行を飲み込まない")
    j, o = run(c, "table", [("a.csv", "a,b\n=1+1,x\n".encode())]); ok(openpyxl.load_workbook(io.BytesIO(o["a.xlsx"])).worksheets[0]["A2"].data_type == "s", "表 =始まりが式にならない")
    # ---- 固定長 ----
    from app.textio import _can
    from app.tools.e_fixed import _WIDE, number
    fx = lambda text, layout, e="cp932", **o: run(c, "fixed", [("d.txt", text if isinstance(text, bytes) else text.encode(e)), layout if isinstance(layout, tuple) else ("定義.csv", layout.encode())], **o)
    said = lambda j, *ks: all(any(k in w for w in j["warnings"]) for k in ks)
    ok(all(len(ch.encode("cp932")) == (2 if _WIDE.match(ch) else 1) for ch in map(chr, range(0x10000)) if not 0xD800 <= ord(ch) < 0xE000 and _can(ch, "cp932")), "固定長 全角と半角の幅が、Shift_JISのバイト数と同じ")
    lay = c.get("/static/fixed-layout.csv").content.decode("utf-8-sig")
    F = "120261226\r\n20012345髙橋　㈱ﾀﾛｳ         0000048000\r\n20000001ﾔﾏﾀﾞ ﾊﾅｺ            000000100-\r\n8000002000000047900\r\n\x1a"
    j, o = fx(F, lay); b = o["d.xlsx"]
    ok(openpyxl.load_workbook(io.BytesIO(b)).sheetnames == ["ヘッダー", "データ", "フッター"] and sheet(b, 1) == [["元の行", "区分", "口座番号", "氏名", "金額"], ["2", "2", "0012345", "髙橋　㈱ﾀﾛｳ", 48000], ["3", "2", "0000001", "ﾔﾏﾀﾞ ﾊﾅｺ", -100]] and sheet(b, 2)[1] == ["4", "8", 2, 47900] and j["warnings"] == [], f"固定長 ひな形の定義で、種別ごとに分ける {sheet(b, 1)} {j['warnings']}")
    ok("ヘッダー1件、データ2件、フッター1件" in j["summary"] and j["preview"]["header"][2] == "口座番号", "固定長 件数と、データの冒頭")
    ok(all(sheet(fx(F, lay, e)[1]["d.xlsx"], n) == sheet(b, n) for e in ("utf-8", "utf-8-sig", "utf-16") for n in range(3)), "固定長 UTF-8などでも、全角を2桁と数える")
    j, o = fx(F, lay, to="csv", line=False, trim=False, encoding="cp932"); ok(list(o) == ["d_データ.csv", "d_フッター.csv", "d_ヘッダー.csv"] and rows(o["d_データ.csv"], "cp932")[1] == ["2", "0012345", "髙橋　㈱ﾀﾛｳ         ", "48000"] and j["raw"]["name"] == "d_データ.csv", f"固定長 CSV {list(o)}")
    wb = openpyxl.Workbook(); wb.active["A1"] = "表紙"; ws = wb.create_sheet("項目")
    for r in (["振込ファイル仕様"], [], ["No", "種別", "項目 名", "桁数", "判定", "型", "小数"], [1, "頭", "区分", 2, 1], [2, None, "名", "８"], [3, "明細", "区分", 2, 2], [4, None, "率", 5, None, "数値", 2]): ws.append(r)
    ws.merge_cells("B4:B5"); ws.merge_cells("B6:B7"); q = io.BytesIO(); wb.save(q)
    j, o = fx("01ABC     \n0200123\n02-0005\n", ("定義.xlsx", q.getvalue()), to="csv", line=False); ok(rows(o["d_頭.csv"])[1] == ["01", "ABC"] and rows(o["d_明細.csv"])[1:] == [["02", "1.23"], ["02", "-0.05"]] and not j["warnings"], f"固定長 Excelの定義(表紙、結合、01が1になる、全角の桁数) {j['warnings']}")
    for k in ("2ｱｲｳｴ", "2ﾃｽ"):
        j, o = fx(k + "\n", "項目名,桁数\n区分,1\n名,4\n", to="csv"); ok(rows(o["d_データ.csv"])[1] == ["1", "2", k[1:]] and said(j, "Shift_JISとして"), f"固定長 半角カナだけでもShift_JISと読む {k}")
    ok([number(*x) for x in (("0000012345", 2), ("5", 2), ("-000", 0), ("+01", 0), ("12.50", 2), ("１２－", 0), ("1234567890123456789", 0), ("1,000", 0), ("①", 0), ("-1-", 0), ("1 2", 0))] == ["123.45", "0.05", "0", "1", "12.50", "-12", "1234567890123456789", None, None, None, None], "固定長 数値の符号と小数")
    j, o = fx("1234567890123456789\n", "項目名,桁数,型\n数,19,数値\n", line=False); ok(sheet(o["d.xlsx"])[1] == ["1234567890123456789"], "固定長 16桁以上は文字で残す")
    L2 = "種別,判定,項目名,桁数,型\nデータ,2,区分,1,\n,,名,4,\n,,数,3,数値\n末尾,9,区分,1,\n"
    j, o = fx("2あい001\n\n2ABCD\n2ABCD001余り\n2Aあい01\n2ABCD0X1\nX?謎\n2ABCD001   \n", L2, to="csv")
    ok(rows(o["d_データ.csv"]) == [["元の行", "区分", "名", "数", "(余り)"], ["1", "2", "あい", "1", ""], ["3", "2", "ABCD", "", ""], ["4", "2", "ABCD", "1", "余り"], ["5", "2", "Aあい", "1", ""], ["6", "2", "ABCD", "0X1", ""], ["8", "2", "ABCD", "1", ""]] and rows(o["d_判定できない行.csv"])[1:] == [["7", "X?謎"]], f"固定長 おかしな行の値を失わない {rows(o['d_データ.csv'])}")
    ok(said(j, "短い行が1行(3行目)", "長い行が2行(4、8行目)", "途中になる行が1行(5行目)", "読めない値が1行(6行目)", "当てはまらない行が1行(7行目)", "「末尾」の行が1件もありません"), f"固定長 おかしな行を知らせる {j['warnings']}")
    j, o = fx("H1\n001\n002\nT2\n", "種別,判定,項目名,桁数\n明細,,番号,3\n頭,先頭行,値,2\n尾,最終行,値,2\n", to="csv", line=False); ok([rows(o[f"d_{k}.csv"])[1:] for k in ("頭", "明細", "尾")] == [[["H1"]], [["001"], ["002"]], [["T2"]]], "固定長 先頭行、最終行、そのほか")
    j, o = fx("1A\n2B\n1C\n2D\n", "種別,判定,項目名,桁数\n頭,1,区分,1\n,,元の行,1\n明細,2,区分,1\n,,値,1\n", to="csv"); ok(rows(o["d_頭.csv"]) == [["元の行", "区分", "元の行_2"], ["1", "1", "A"], ["3", "1", "C"]], "固定長 くり返すヘッダーと、重なる項目名")
    j, o = fx("あA1\n", "項目名,桁数\n名,2\n番,1\n", to="csv", line=False, unit="chars"); ok(rows(o["d_データ.csv"])[1] == ["あA", "1"], "固定長 文字数で数える")
    T, D = ("d.txt", b"1\n"), ("a.csv", "項目名,桁数\nx,1\n".encode())
    ok([k in run(c, "fixed", fs)[0]["error"] for fs, k in (([T], "定義ファイルがありません"), ([D], "固定長ファイルがありません"), ([T, D, ("b.csv", D[1])], "決められません"))] == [True] * 3, "固定長 ファイルの過不足の案内")
    for text, k in (("a,b\n1,2\n", "定義ファイルとして読めません"), ("項目名,桁数\n金額,x\n", "「金額」の桁数"), ("項目名,桁数\n金額,0\n", "桁数"), ("項目名,桁数,型\nx,1,日付\n", "「日付」"), ("項目名,桁数,小数\nx,1,2\n", "型を「数値」"), ("種別,項目名,桁数\nA,x,1\nB,x,1\n", "見分けられる"), ("判定,項目名,桁数\n9,x,1\n", "1桁目から1桁が「9」")):
        ok(k in (e := fx("1\n", text)[0]["error"]), f"固定長 定義の間違い {e}")
    ok("改行がなく" in fx("12" * 9, "項目名,桁数\nx,2\n")[0]["error"] and "2行目" in fx(b"12\n\x81\n", "項目名,桁数\nx,2\n")[0]["error"], "固定長 改行のないものと、読めない文字の案内")
    # ---- PDF ----
    import pypdfium2
    from PIL import Image
    from reportlab.pdfgen import canvas
    from app.tools.f_pdf import pick
    def mk(tag, n):
        b = io.BytesIO(); cv = canvas.Canvas(b, pagesize=(300, 400))
        for i in range(n): cv.drawString(50, 200, f"{tag}{i + 1}"); cv.showPage()
        cv.save(); return b.getvalue()
    def pg(b):
        d = pypdfium2.PdfDocument(b); return [d[i].get_textpage().get_text_range().strip() for i in range(len(d))]
    pic = io.BytesIO(); Image.new("RGBA", (200, 100), (0, 0, 0, 0)).save(pic, "PNG")
    B, A = mk("B", 2), mk("A", 12)
    j, o = run(c, "pdf", [("b.pdf", B), ("a.pdf", mk("A", 1)), ("p.png", pic.getvalue())]); ok(pg(o["まとめ.pdf"]) == ["B1", "B2", "A1", ""], "PDF 出した順に結合し、画像も入る")
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as q: q.writestr("10.pdf", mk("X", 1)); q.writestr("2.pdf", mk("Y", 1))
    j, o = run(c, "pdf", [("z.zip", z.getvalue())]); ok(pg(o["まとめ.pdf"]) == ["Y1", "X1"], "PDF ZIPの中は2が10より前")
    j, o = run(c, "pdf", [("a.pdf", A)], action="split", every="5"); ok({k: len(pg(v)) for k, v in o.items()} == {"a_p01-05.pdf": 5, "a_p06-10.pdf": 5, "a_p11-12.pdf": 2}, "PDF 分割")
    j, o = run(c, "pdf", [("a.pdf", A)], action="extract", pages="１１－、3,1-2"); ok(pg(o["a_抜き出し.pdf"]) == ["A11", "A12", "A3", "A1", "A2"], "PDF 書いた順に抜き出す(全角も可)")
    j, _ = run(c, "pdf", [("a.pdf", A)], action="extract", pages="13"); ok("全12ページ" in j["error"], "PDF ないページを知らせる")
    j, o = run(c, "pdf", [("b.pdf", B)], action="rotate", pages="2"); d = pypdfium2.PdfDocument(o["b_回転.pdf"]); ok([d[0].get_rotation(), d[1].get_rotation()] == [0, 90], "PDF 指定ページだけ回転")
    j, o = run(c, "pdf", [("b.pdf", B)], action="image", dpi="96", pages="2"); im = Image.open(io.BytesIO(o["b_p2.png"])); ok(len(o) == 1 and im.size == (400, 534), f"PDF 画像にする {im.size}")
    j, o = run(c, "pdf", [("p.png", pic.getvalue())], action="frompic"); d = pypdfium2.PdfDocument(o["p.pdf"]); ok(min(d[0].render().to_pil().convert("L").getdata()) > 250, "PDF 透明な画像の背景は白")
    j, o = run(c, "pdf", [("b.pdf", B)], action="text"); ok(o["b.txt"].decode("utf-8-sig") == "B1\r\n\r\nB2", "PDF 文字を取り出す")
    blank = io.BytesIO(); Image.new("RGB", (100, 100), "white").save(blank, "PDF")
    j, _ = run(c, "pdf", [("s.pdf", blank.getvalue())], action="text"); ok("文字の読み取り" in j["error"], "PDF 文字がなければOCRを案内")
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(B))); w.encrypt("x"); e = io.BytesIO(); w.write(e)
    ok(all("パスワード" in run(c, "pdf", [("e.pdf", e.getvalue())], action=a)[0]["error"] for a in ("merge", "text")), "PDF パスワード付きの案内")
    # ---- PDFの並べ替えとページ番号 ----
    from pypdf.generic import RectangleObject
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(mk("T", 1)))); w.pages[0].rotate(90); made = io.BytesIO(); w.write(made); T = made.getvalue()
    j, o = run(c, "pdf", [("b.pdf", B), ("p.png", pic.getvalue()), ("t.pdf", T)], action="arrange", order=[[2, 0, 90], [0, 1, 270], [1, 0, 0], [0, 0, 0], [0, 0, 180]])
    d = pypdfium2.PdfDocument(o["並べ替え.pdf"]); ok(pg(o["並べ替え.pdf"]) == ["T1", "B2", "", "B1", "B1"] and [x.get_rotation() for x in d] == [180, 270, 0, 0, 180], "PDF 混ぜて並べ替え、もとの向きに足して回転")
    j, o = run(c, "pdf", [("z.zip", z.getvalue())], action="arrange", order=[[1, 0, 0], [0, 0, 0]]); ok(pg(o["並べ替え.pdf"]) == ["X1", "Y1"], "PDF ZIPの中も並べ替え")
    for bad, why in ([], "ページを表示する"), ([[0, 2, 0]], "全2ページ"), ([[1, 0, 0]], "全1件"):
        j, _ = run(c, "pdf", [("b.pdf", B)], action="arrange", order=bad); ok(why in j["error"], f"PDF 並べ替え {bad} の案内")
    for bad in ("1", [[0, 0]], [[0, 0, 45]], [[-1, 0, 0]], [[True, 0, 0]], [[0, 0, 0]] * (config.MAX_EDIT_PAGES + 1)):
        ok("正しくありません" in run(c, "pdf", [("b.pdf", B)], action="arrange", order=bad)[0]["detail"], f"PDF 並びの形の間違い {str(bad)[:20]}")
    def thumbs(*files):
        j = c.post("/api/jobs", data=dict(tool="pdfpages"), files=[("files", f) for f in files]).json()
        while j["state"] in ("waiting", "running"): time.sleep(.05); j = c.get("/api/jobs/" + j["id"]).json()
        return j
    j = thumbs(("bad.pdf", b"%PDF-1.4 zzz"), ("b.pdf", B), ("p.png", pic.getvalue())); u = f"/api/jobs/{j['id']}/pages/"
    ok([x["pages"] for x in j["preview"]["files"]] == [0, 2, 1] and "bad.pdf" in j["warnings"][0], "縮小画像 読めないファイルがあっても番号がずれない")
    r = c.get(u + "0"); ok(r.headers["content-type"] == "image/jpeg" and Image.open(io.BytesIO(r.content)).size == (240, 320) and [c.get(u + str(i)).status_code for i in (2, 3)] == [200, 404], "縮小画像 大きさと枚数")
    ok(all(x["id"] != j["id"] for x in c.get("/api/state").json()["mine"]) and all(t["id"] != "pdfpages" for t in c.get("/api/tools").json()["tools"]), "縮小画像 一覧に出さない")
    ok(TestClient(app).get(u + "0").status_code == 404, "縮小画像 ほかのブラウザからは見えない")
    ok(c.delete("/api/jobs/" + j["id"]).status_code == 204 and c.get(u + "0").status_code == 404, "縮小画像 消せる")
    keep, config.MAX_EDIT_PAGES = config.MAX_EDIT_PAGES, 5
    ok("合計5ページ" in thumbs(("a.pdf", A))["error"], "縮小画像 上限"); config.MAX_EDIT_PAGES = keep
    w = PdfWriter()
    for i in range(4): q = w.add_page(PdfReader(io.BytesIO(blank.getvalue())).pages[0]); q.mediabox = RectangleObject((0, 0, 300, 400)); q.cropbox = RectangleObject((20, 30, 280, 380)); q.rotate(i * 90)
    made = io.BytesIO(); w.write(made)
    for place in ("bl", "bc", "br", "tl", "tc", "tr"):
        j, o = run(c, "pdf", [("n.pdf", made.getvalue())], action="number", place=place, style="dash", margin="10"); where = []
        for q in pypdfium2.PdfDocument(o["n_番号付き.pdf"]):
            im = q.render(scale=4).to_pil().convert("L"); x0, y0, x1, y1 = [v / 4 for v in im.point(lambda v: 255 * (v < 128)).getbbox()]; W, H = im.width / 4, im.height / 4; m = 720 / 25.4
            where.append(x1 - x0 > y1 - y0 and abs((H - y1 if place[0] == "b" else y0) - m) < 1.5 and abs({"l": x0 - m, "c": (x0 + x1 - W) / 2, "r": W - x1 - m}[place[1]]) < 1.5)
        ok(where == [True] * 4, f"PDF 番号の位置 {place}(4つの向きと切り抜き)")
    j, o = run(c, "pdf", [("a.pdf", mk("A", 3)), ("x.pdf", mk("X", 1))], action="number", style="total", start="５", first="2")
    ok([t.split() for t in pg(o["a_番号付き.pdf"])] == [["A1"], ["A2", "5", "/", "6"], ["A3", "6", "/", "6"]] and "x.pdf" in j["warnings"][0], "PDF 表紙を飛ばし、最初の番号を変える")
    j, o = run(c, "pdf", [("b.pdf", B)], action="arrange", order=[[0, 1, 90], [0, 0, 0]], numbers=True); ok([t.split() for t in pg(o["並べ替え.pdf"])] == [["B2", "1"], ["B1", "2"]], "PDF 並べ替えた後の順に番号")
    ok("大きすぎ" in run(c, "pdf", [("b.pdf", B)], action="number", margin="200")[0]["error"] and all(k in run(c, "pdf", [("b.pdf", B)], action="number", **{n: v})[0]["detail"] for n, v, k in (("margin", "x", "距離"), ("start", "", "最初の番号"), ("first", "0", "1以上"))), "PDF 番号の指定の間違い")
    # ---- PDFのMarkdown化 ----
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    pdfmetrics.registerFont(UnicodeCIDFont("HeiseiMin-W3"))
    def draw(*sheets):
        b = io.BytesIO(); cv = canvas.Canvas(b, pagesize=(420, 600))
        for sheet_ in sheets:
            for x, y, s, *z in sheet_:
                if s is None: cv.line(x, y, *z)
                elif s == "回す": cv.translate(420, 0); cv.rotate(90)
                elif s == "拡大": cv.saveState(); cv.translate(x, y); cv.scale(20, 20); cv.setFont("HeiseiMin-W3", 1); cv.drawString(0, 0, z[0]); cv.restoreState()
                else: cv.setFont("HeiseiMin-W3", z[0] if z else 10); cv.drawString(x, y, s)
            cv.showPage()
        cv.save(); return b.getvalue()
    md = lambda o: o["a.md"].decode()
    L = "この行は右の端まで文字が続いているので次の行へとつながりますよ"
    grid_ = [(50, y, None, 350, y) for y in (380, 360, 340, 320)] + [(x, 320, None, x, 380) for x in (50, 150, 350)]
    cells = [(55 + 100 * k, 366 - 20 * i, v) for i, r in enumerate([("品名", "数量"), ("鋼板", "12"), ("塗料", "5|6")]) for k, v in enumerate(r)]
    edge = lambda n: [(50, 580, "社内資料"), (205, 20, f"- {n} -")]
    two = [(x, 480 - 16 * i - d, (s * 5)[:15] if i < 5 else s + "終わり。") for x, d, s in ((50, 0, "左の段"), (230, 4, "右の段")) for i in range(6)]
    P1 = edge(1) + [(50, 540, "資材の報告", 20), (50, 510, "1 目的", 14), (60, 490, L), (50, 474, "二行目です。"), (60, 458, "次の段落 a*b <tag>"),
                    (50, 440, "・りんご"), (62, 424, "・青いもの"), (50, 408, "・みかん"), (50, 290, "表の後の文です。"), (50, 60, L)] + grid_ + cells
    doc = draw(P1, edge(2) + [(50, 540, "ページの続きです。"), (50, 510, "2 方法", 14)] + two, edge(3) + [(50 + 120 * k, 500 - 16 * i, f"{v}{i}") for i in range(4) for k, v in enumerate(("項目", "金額", "備考"))])
    j, o = run(c, "pdfmd", [("a.pdf", doc)]); m = md(o)
    ok(m.startswith(f"<!-- 1ページ -->\n\n# 資材の報告\n\n## 1 目的\n\n{L}二行目です。\n\n次の段落 a\\*b \\<tag>\n\n- りんご\n  - 青いもの\n- みかん\n\n| 品名 | 数量 |\n| --- | --- |\n| 鋼板 | 12 |\n| 塗料 | 5\\|6 |\n\n表の後の文です。"), f"Markdown 見出し、段落、箇条書き、表、記号 {m[:400]}")
    ok(L + "ページの続きです。\n\n<!-- 2ページ -->\n\n## 2 方法" in m, "Markdown ページをまたぐ段落をつなぐ")
    ok("左の段終わり。\n\n右の段" in m and "\t右の段" not in m, "Markdown 2段組みを段ごとに読む")
    ok("社内資料" not in m and "- 2 -" not in m and any("社内資料" in w and "ページ番号" in w for w in j["warnings"]), "Markdown ヘッダーとページ番号を除いて知らせる")
    ok("項目0\t金額0\t備考0" in m and any("罫線のない表" in w for w in j["warnings"]), "Markdown 罫線のない表は知らせる")
    j, o = run(c, "pdfmd", [("a.pdf", doc)], trim=False, marks=False); ok("社内資料" in md(o) and "<!--" not in md(o) and "\t右の段" not in md(o), "Markdown 除かない、ページの印なし")
    turned = [(0, 0, "回す"), (50, 380, "拡大", "大きな題"), (50, 340, "回したページの本文です。")]
    j, o = run(c, "pdfmd", [("a.pdf", draw(turned, []))]); ok(md(o) == "<!-- 1ページ -->\n\n# 大きな題\n\n回したページの本文です。\n\n<!-- 2ページ -->\n" and any("(2ページ)" in w for w in j["warnings"]), f"Markdown 横倒しのページ、行列で決めた大きさ、文字のないページ {md(o)!r}")
    stat = [(50, y, None, 350, y) for y in (380, 360, 300)] + [(x, 300, None, x, 380) for x in (50, 150, 250, 350)] + [(55 + 100 * k, y, v) for y, r in ((366, ("費目", "金額", "割合")), (346, ("食料", "100", "1.5")), (328, ("住居", "200", "2.5")), (310, ("教育", "300", "3.5"))) for k, v in enumerate(r)]
    j, o = run(c, "pdfmd", [("a.pdf", draw(stat))]); ok("| 食料 | 100 | 1.5 |\n| 住居 | 200 | 2.5 |\n| 教育 | 300 | 3.5 |" in md(o), "Markdown 横の罫線を省いた表も行に分ける")
    j, _ = run(c, "pdfmd", [("s.pdf", blank.getvalue())]); ok(j["state"] == "error" and "文字読み取り" in j["error"], "Markdown 文字がなければOCRを案内")
    j, o = run(c, "pdfmd", [("e.pdf", e.getvalue()), ("a.pdf", B)]); ok(list(o) == ["a.md"] and "パスワード" in j["warnings"][0], "Markdown 開けないものは知らせて続ける")
    ok(pick("2-3", 5, "") == [1, 2] and pick("", 2, "") == [0, 1], "PDF ページ指定")
    from concurrent.futures import ThreadPoolExecutor
    from app.pdf import pages
    p = WORK / "many.pdf"; p.write_bytes(mk("M", 40))
    with ThreadPoolExecutor(4) as ex: got = list(ex.map(lambda _: sum(1 for _ in pages(p, 72)[1]()), range(8)))
    p.unlink(); ok(got == [40] * 8, "PDF 同時に描画しても落ちない")
    # ---- 表記 ----
    t = "氏名,日付,備考\r\nﾔﾏﾀﾞ　　太郎 ,Ｒ８．１２．２６,①㈱ＡＢＣ～１２\r\n"
    j, o = run(c, "normalize", [("a.csv", t.encode("cp932"))], date="iso"); ok(o["a.csv"].decode("cp932") == "氏名,日付,備考\r\nヤマダ　太郎,2026-12-26,①㈱ABC～12\r\n", f"表記 半角・カナ・空白・日付。①㈱～と文字コードは変えない {o['a.csv'].decode('cp932')}")
    def dates(style, *v):
        j, o = run(c, "normalize", [("d.csv", ("日付\n" + "\n".join(v) + "\n").encode())], date=style); return [r[0] for r in rows(o["d.csv"])][1:], " ".join(j["warnings"])
    v = ["平成31年4月30日", "令和元年5月1日", "昭和64年1月7日", "平成元年1月8日", "S20.8.15", "2026年1月2日 9:05"]
    ok(dates("iso", *v)[0] == ["2019-04-30", "2019-05-01", "1989-01-07", "1989-01-08", "1945-08-15", "2026-01-02 9:05"], "表記 和暦→西暦の境目")
    ok(dates("wareki", "2019-04-30", "2019/5/1", "1989-01-07", "1989-01-08", "1926-12-25", "1912-07-29")[0] == ["平成31年4月30日", "令和元年5月1日", "昭和64年1月7日", "平成元年1月8日", "昭和元年12月25日", "明治45年7月29日"], "表記 西暦→和暦の境目")
    v = ["01/02/03", "平成31年5月1日", "2026/2/30", "明治5年1月1日", "S1-2-3", "20261226", "192.168.1.1"]
    got, w = dates("iso", *v); ok(got == v and all(k in w for k in ("順が決められない", "元号の期間", "存在しない", "旧暦")), "表記 決められない日付は変えずに知らせる")
    j, o = run(c, "normalize", [("a.txt", "　令和8年12月26日に　\n\n同じ\n同じ\n電話03-2026-12-26\n".encode())], date="slash", dup=True); ok(o["a.txt"].decode() == "　2026/12/26に\n\n同じ\n電話03-2026-12-26\n", f"表記 文章の中の日付、字下げ、同じ行 {o['a.txt'].decode()!r}")
    j, o = run(c, "normalize", [("a.csv", "a,b\n１,２\n1,２\n".encode())], columns="a", dup=True); ok(rows(o["a.csv"]) == [["a", "b"], ["1", "２"]], "表記 選んだ列だけそろえて重複を消す")
    j, _ = run(c, "normalize", [("a.csv", b"a,b\n1,2\n")], columns="c"); ok("「c」" in j["error"], "表記 ない列を知らせる")
    # ---- Word、PowerPoint ----
    def pack(**parts):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as q:
            for k, v in parts.items(): q.writestr(k, v)
        return b.getvalue()
    NS = 'xmlns:w="urn:w" xmlns:a="urn:a" xmlns:p="urn:p" xmlns:r="urn:r" xmlns:mc="urn:mc"'
    rel = lambda *x: "<Relationships>" + "".join(f'<Relationship Id="{i}" Type="http://x/{t}" Target="{to}"/>' for i, t, to in x) + "</Relationships>"
    P = lambda s, pr="": f"<w:p><w:pPr>{pr}</w:pPr><w:r><w:t>{s}</w:t></w:r></w:p>"
    tc = lambda s, pr="": f"<w:tc><w:tcPr>{pr}</w:tcPr>{P(s)}</w:tc>"
    box = lambda s: f"<w:txbxContent>{P(s)}</w:txbxContent>"
    def docx(body, **more):
        return pack(**{"_rels/.rels": rel(("r1", "officeDocument", "word/document2.xml")), "word/document2.xml": f"<w:document {NS}><w:body>{body}</w:body></w:document>",
                       "word/_rels/document2.xml.rels": rel(("r1", "styles", "styles.xml"), ("r2", "footnotes", "/word/footnotes.xml"), ("r3", "header", "header1.xml")),
                       "word/styles.xml": f'<w:styles {NS}><w:style w:styleId="1"><w:name w:val="heading 1"/></w:style><w:style w:styleId="x"><w:name w:val="独自"/><w:basedOn w:val="1"/></w:style></w:styles>',
                       "word/footnotes.xml": f'<w:footnotes {NS}><w:footnote w:id="2">{P("注の文")}</w:footnote></w:footnotes>',
                       "word/header1.xml": f"<w:hdr {NS}>{P('社外秘')}</w:hdr>", **more})
    body = (P("概要", '<w:pStyle w:val="x"/>') + '<w:p><w:r><w:t>本文</w:t></w:r><w:ins><w:r><w:t>追加</w:t></w:r></w:ins><w:del><w:r><w:delText>消した</w:delText></w:r></w:del><w:r><w:footnoteReference w:id="2"/></w:r></w:p>'
            + f'<w:tbl><w:tr>{tc("区分", "<w:vMerge w:val=\'restart\'/>")}{tc("計", "<w:gridSpan w:val=\'2\'/>")}</w:tr><w:tr>{tc("", "<w:vMerge/>")}{tc("=1+1")}{tc("b|c")}</w:tr></w:tbl>'
            + f'<w:p><w:r><mc:AlternateContent><mc:Choice>{box("枠の中")}</mc:Choice><mc:Fallback>{box("枠の中")}</mc:Fallback></mc:AlternateContent></w:r></w:p>' + P("終わり"))
    j, o = run(c, "office", [("報告.docx", docx(body))], formats=["txt", "md", "xlsx", "csv"])
    ok(o["報告.txt"].decode("utf-8-sig").split("\r\n") == ["概要", "本文追加[注1]", "区分\t計\t計", "区分\t=1+1\tb|c", "枠の中", "終わり", "[注1] 注の文"], f"Word 順番、変更履歴、結合セル、枠、脚注 {o['報告.txt'].decode('utf-8-sig')!r}")
    ok(o["報告.md"].decode().startswith("# 概要\n\n本文追加") and "| 区分 | =1+1 | b\\|c |" in o["報告.md"].decode(), "Word 見出しはスタイルの名前と継承で見分ける")
    ok(sheet(o["報告.xlsx"]) == rows(o["報告_表1.csv"]) == [["区分", "計", "計"], ["区分", "=1+1", "b|c"]] and any("ヘッダー" in w for w in j["warnings"]), "Word 表だけ取り出し、含めないものを知らせる")
    sp = lambda s, ph="": f"<p:sp><p:nvSpPr><p:nvPr>{ph}</p:nvPr></p:nvSpPr><p:txBody><a:p><a:r><a:t>{s}</a:t></a:r></a:p></p:txBody></p:sp>"
    sl = lambda x, a="": f"<p:sld {NS} {a}><p:cSld><p:spTree>{x}</p:spTree></p:cSld></p:sld>"
    deck = pack(**{"_rels/.rels": rel(("r1", "officeDocument", "ppt/presentation.xml")), "ppt/presentation.xml": f'<p:presentation {NS}><p:sldIdLst><p:sldId id="256" r:id="b"/><p:sldId id="257" r:id="a"/></p:sldIdLst></p:presentation>',
                   "ppt/_rels/presentation.xml.rels": rel(("a", "slide", "slides/slide1.xml"), ("b", "slide", "slides/slide2.xml")),
                   "ppt/slides/slide1.xml": sl(sp("後"), 'show="0"'), "ppt/slides/slide2.xml": sl(sp("題", '<p:ph type="title"/>') + f"<p:grpSp>{sp('組の中')}</p:grpSp>" + sp("9", '<p:ph type="sldNum"/>')),
                   "ppt/slides/_rels/slide2.xml.rels": rel(("n", "notesSlide", "../notesSlides/n1.xml")), "ppt/notesSlides/n1.xml": sl(sp("話すこと", '<p:ph type="body"/>'))})
    j, o = run(c, "office", [("d.pptx", deck)]); ok(o["d.txt"].decode("utf-8-sig") == "【スライド 1】\r\n題\r\n組の中\r\nノート\r\n話すこと\r\n\r\n【スライド 2】\r\n後" and "非表示" in j["warnings"][0], f"PowerPoint 並び順、グループ、ノート、非表示 {o['d.txt'].decode('utf-8-sig')!r}")
    j, o = run(c, "office", [("d.pptx", deck)], notes=False); ok("話すこと" not in o["d.txt"].decode("utf-8-sig") and any("ノート" in w for w in j["warnings"]), "PowerPoint ノートを除いたら知らせる")
    evil = pack(**{"_rels/.rels": rel(("r1", "officeDocument", "d.xml")), "d.xml": f'<!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/passwd">]><w:document {NS}><w:body>{P("前&x;")}</w:body></w:document>'})
    j, o = run(c, "office", [("e.docx", evil), ("鍵.docx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 600), ("壊.pptx", b"zzz")])
    ok(o["e.txt"].decode("utf-8-sig") == "前" and all(any(k in w for w in j["warnings"]) for k in ("保護", "壊れている")), "Office 外部実体を読まず、開けないものは知らせて続ける")
    for x in c.get("/api/state").json()["mine"]: c.delete("/api/jobs/" + x["id"])


def test_usage(c):
    from pypdf import PdfWriter
    def logged():
        b = b"".join(p.read_bytes() for p in LOGS.glob("*.csv"))
        return b.decode("utf-8-sig"), list(csv.DictReader(io.StringIO(b.decode("utf-8-sig"))))
    def last(): return logged()[1][-1]
    def blanks(n):
        w, b = PdfWriter(), io.BytesIO()
        for _ in range(n): w.add_blank_page(200, 200)
        w.write(b); return b.getvalue()
    two = [("b.pdf", blanks(2))]
    # ---- 入力の確かめ ----
    row = lambda v: core.problem(next(f for f in core.TOOLS["excel"].fields if f["name"] == "header"), dict(header=v))
    ok([bool(row(v)) for v in ("", " ", "0", "3", "3-4", "3〜4", "３−４", " 3 ～ 4 ", "3ー4", "3-3")] == [False] * 10, "見出しの行 いろいろな横線と全角を受け付ける")
    ok(all(row(v) for v in ("5-3", "0-3", "3-", "x", "3,4", "1 2", "-3", "10-9")), "見出しの行 逆順などを断る")
    ask = lambda **o: run(c, "pdf", two, **o)[0]
    ok(all("ページ" in ask(action="extract", pages=v).get("detail", "") for v in ("", " ", "2-1", "0", "1-2-3", "a", "1,,2")), "ページ 空欄、逆順、0ページを受付で断る")
    ok(all(ask(action="extract", pages=v)["state"] == "done" for v in ("1−2", "１〜２", "2、1", "2-", "1, 2,")), "ページ いろいろな書き方を受け付ける")
    ok(ask(action="merge", every="x", pages="x", margin="x")["state"] == "done" and ask(action="rotate", pages="")["state"] == "done", "使わない欄では断らず、必須でない欄は空欄でよい")
    ok(all("何ページごと" in ask(action="split", every=v)["detail"] for v in ("0", "", "100000", "1.5", "-1")), "何ページごとに分けるか")
    f = next(f for t in c.get("/api/tools").json()["tools"] if t["id"] == "pdf" for f in t["fields"] if f["name"] == "pages")
    ok(f["check"]["pattern"] and f["required"] == {"action": ["extract"]}, "規則を画面に渡す")
    # ---- 利用記録 ----
    ask(action="extract", pages="2-1"); r = last()
    ok([r[k] for k in ("種別", "機能", "設定", "結果", "分類", "欄", "入力値", "形式", "件数")] == ["受付前", "pdf", "action=extract", "受付不可", "入力", "pages", "「2-1」", "pdf:1", "1"], f"記録 受付で断った入力 {r}")
    ask(action="extract", pages="9"); r = last()
    ok([r[k] for k in ("種別", "結果", "分類", "欄", "入力値")] == ["変換", "エラー", "入力", "pages", "「9」"] and r["場所"].startswith("f_pdf.py:pick:") and "action=extract" in r["設定"], f"記録 まとめのエラーではなく、もとの原因が残る {r}")
    ask(action="merge"); r = last(); ok(r["結果"] == "完了" and r["分類"] == "" and r["設定"] == "action=merge" and r["利用者"].startswith("u"), f"記録 完了 {r}")
    run(c, "pdf", [("極秘の名前.pdf", b"zzz")] + two, action="text"); run(c, "pdf", [("極秘の名前.pdf", b"zzz"), ("c.pdf", blanks(3))], action="split"); r = last()
    ok([r[k] for k in ("結果", "分類", "件数")] == ["一部失敗", "ファイル", "2"] and "open_pdf" in r["場所"], f"記録 一部失敗 {r}")
    run(c, "normalize", [("極秘の名前.csv", "秘密の列,b\n秘密の値,2\n".encode())], columns="山田太郎"); r = last()
    ok([r[k] for k in ("結果", "分類", "欄", "入力値")] == ["エラー", "入力", "columns", "4字(漢字)"], f"記録 文字の欄は字数と種類だけ {r}")
    run(c, "xml", [("極秘の名前.xml", b"<a><himitsu><b>1</b></himitsu></a>")], record="nai"); ok(last()["入力値"] == "3字(英字)", "記録 要素名の原文を残さない")
    d = usage.describe
    ok([d(v, True) for v in ("1-3", "１−３、５", "7.5", "")] == ["「1-3」", "「1-3,5」", "「7.5」", "(空欄)"], "記録 数字の欄は原文")
    ok(all("「" not in d(v, True) for v in ("12345678", "山田", "090-1234-5678", "1980/01/02", "1980-01-02", "1234 5678", "3 山田", "1," * 30)), "記録 電話番号や日付、ほかの文字は原文を残さない")
    c.post("/api/jobs", data=dict(tool="excel"), files=[("files", ("報告.極秘の名前", b"x"))]); time.sleep(.2); ok(last()["形式"] == "その他:1", "記録 知らない拡張子を書かない")
    class Bad(core.Tool):
        id, name, accept = "bad", "試験", (".txt",)
        def run(self, ctx, files, opts): raise KeyError("極秘の名前")
    core.TOOLS["bad"] = Bad(); run(c, "bad", [("a.txt", b"x")]); r = last(); del core.TOOLS["bad"]
    ok(r["分類"] == "想定外" and r["場所"].startswith("KeyError test_all.py:run:"), f"記録 想定外 {r}")
    keep, config.MAX_UPLOAD_MB = config.MAX_UPLOAD_MB, 0
    ok(c.post("/api/jobs", data=dict(tool="pdf"), files=[("files", two[0])]).status_code == 413 and [last()[k] for k in ("分類", "欄", "場所")] == ["上限", "容量", "413"], "記録 容量の超過"); config.MAX_UPLOAD_MB = keep
    keep, config.MAX_QUEUE = config.MAX_QUEUE, 0
    ok("混み合って" in ask(action="merge")["detail"] and [last()[k] for k in ("分類", "場所", "機能")] == ["混雑・容量", "503", "pdf"], "記録 混雑"); config.MAX_QUEUE = keep
    # ---- 画面で止めた分 ----
    tell = lambda **d: c.post("/api/blocked", json=d).status_code
    ok(tell(tool="pdf", field="pages", value="3-1") == 204 and [last()[k] for k in ("欄", "入力値", "場所")] == ["pages", "「3-1」", "画面"], "画面で止めた入力")
    ok(tell(tool="pdf", limit="容量", count=3, kb=400000) == 204 and [last()[k] for k in ("分類", "欄", "件数", "合計KB")] == ["上限", "容量", "3", "400000"], "画面で止めた容量")
    n = len(logged()[1])
    ok([tell(tool="pdf", field="極秘の名前", value="1"), tell(tool="normalize", field="columns", value="極秘の名前"), tell(limit="容量", count="極秘の名前", kb=1), tell(tool="pdf", field="pages", value="1" * 3000), tell(tool=["pdf"], field="pages", value="1")] == [400, 400, 400, 413, 400] and len(logged()[1]) == n, "画面からの記録に、決めていない内容を入れられない")
    text = logged()[0]; ok(not any(w in text for w in ("極秘", "秘密", "himitsu", "nai", "山田", "b.pdf", c.cookies["anycaster_browser"])), "記録 ファイル名、列名、要素名、Cookieが残らない")
    # ---- 書けないとき、消すとき ----
    keep, config.LOG_DIR = config.LOG_DIR, LOGS / "file" / "x"; (LOGS / "file").write_text("")
    ok(ask(action="merge")["state"] == "done" and len(usage._waiting) == 1 and "利用記録を書けません" in log.getvalue(), "記録を書けなくても変換できる")
    config.LOG_DIR = keep; usage.flush(); ok(len(logged()[1]) == n + 1 and not usage._waiting, "書けるようになると足される")
    now = time.localtime(); ago = lambda k: LOGS / f"usage-{(now.tm_year * 12 + now.tm_mon - 1 - k) // 12}-{(now.tm_year * 12 + now.tm_mon - 1 - k) % 12 + 1:02}.csv"
    ago(12).write_text(""); ago(13).write_text(""); (LOGS / "usage-memo.csv").write_text(""); usage.purge()
    ok(ago(12).exists() and not ago(13).exists() and ago(0).exists() and (LOGS / "usage-memo.csv").exists(), "古い月だけを消す"); ago(12).unlink()
    keep, config.LOG_MONTHS = config.LOG_MONTHS, 0; ask(action="merge"); usage.purge(); ok(len(logged()[1]) == n + 1 and ago(0).exists(), "0なら記録も掃除もしない"); config.LOG_MONTHS = keep
    for x in c.get("/api/state").json()["mine"]: c.delete("/api/jobs/" + x["id"])


def test_ocr(c):
    if next(t for t in c.get("/api/tools").json()["tools"] if t["id"] == "ocr")["unavailable"]:
        raise SystemExit('NG: NDLOCR-Liteがありません')
    else:
        from PIL import Image, ImageDraw, ImageFont
        import glob
        fonts = [f for p in ("C:/Windows/Fonts/BIZ-UDMinchoM.ttc", "C:/Windows/Fonts/yumin.ttf", "C:/Windows/Fonts/YuGothM.ttc", "C:/Windows/Fonts/meiryo.ttc", "C:/Windows/Fonts/msgothic.ttc", "/usr/share/fonts/**/NotoSerifCJK-Regular.ttc", "/System/Library/Fonts/*明朝*") for f in glob.glob(p, recursive=True)]
        if not fonts and not os.environ.get("CI"):      # 利用者のPCにフォントがないだけで setup を止めない。CIでは失敗にする
            SKIPPED.append("日本語フォントがないため、OCRの読み取り試験は省略")
            return
        F = ImageFont.truetype(fonts[0], 36)
        im = Image.new("RGB", (1654, 2339), "white"); d = ImageDraw.Draw(im)
        d.text((180, 180), "資材購入の内訳を次のとおり報告します。", font=F, fill=20)
        tb = [["品名", "数量", "金額"], ["鋼板", "12", "48,000円"], ["ボルト", "300", "9,000円"], ["塗料", "5", "21,500円"]]
        for y in range(5): d.line((180, 320 + y * 90, 1380, 320 + y * 90), fill=0, width=3)
        for x in range(4): d.line((180 + x * 400, 320, 180 + x * 400, 680), fill=0, width=3)
        for y, r in enumerate(tb):
            for x, v in enumerate(r): d.text((210 + x * 400, 342 + y * 90), v, font=F, fill=20)
        d.text((180, 800), "納入は十二月二十六日に完了しました。", font=F, fill=20)
        b = io.BytesIO(); im.save(b, "PNG"); pdf = io.BytesIO(); im.save(pdf, "PDF", resolution=200, save_all=True, append_images=[im])
        s = time.time(); j, o = run(c, "ocr", [("内訳.png", b.getvalue()), ("控え.pdf", pdf.getvalue()), ("壊れ.pdf", b"%PDF-1.4 zzz")], formats=["txt", "pdf", "xlsx", "csv", "md", "json", "xml"])
        print(f"   3ページ {time.time() - s:.1f}秒", j["summary"], j["warnings"], j["error"])
        ok(j["state"] == "done" and "購入の内訳" in o["内訳.txt"].decode("utf-8-sig"), "OCR 本文")
        got = rows(o["内訳_p1_表1.csv"]); print("   表:", got)
        import difflib      # 書体で1文字ほど変わることがあるので、中身は9割の一致で見る
        ok([len(r) for r in got] == [3] * 4 and difflib.SequenceMatcher(None, str(got), str(tb)).ratio() > .9, "OCR 表の構造と中身")
        import pypdfium2
        for n, pg in (("内訳_検索可.pdf", 1), ("控え_検索可.pdf", 2)):
            doc = pypdfium2.PdfDocument(o[n]); ok(len(doc) == pg and "購入" in doc[pg - 1].get_textpage().get_text_range(), f"OCR {n} が検索できる")
        ok(len(json.loads(o["控え.json"])["pages"]) == 2 and any("壊れ.pdf" in w for w in j["warnings"]), "OCR JSONと壊れたPDFの報告")
SKIPPED = []
PARTS = dict(main=test_main, new=test_new, usage=test_usage, ocr=test_ocr)
with contextlib.redirect_stderr(log), TestClient(app) as client:
    for part in sys.argv[1:] or PARTS:
        PARTS[part](client)
ok(not list(WORK.iterdir()), "止めると一時フォルダごと消える")
shutil.rmtree(WORK, ignore_errors=True)
shutil.rmtree(LOGS, ignore_errors=True)
print(f"全{N}項目 合格" + "".join(f"({s})" for s in SKIPPED))
