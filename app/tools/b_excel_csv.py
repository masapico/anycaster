"""見た目重視のExcelを、集計やシステム取り込みに使えるCSVにする。"""
import datetime as dt
import math
import re
import unicodedata
import zipfile
from statistics import median

from ..core import Tool, UserError, field, log_error, register
from ..textio import ENCODINGS, NOTES, QUOTES, preview, warn_formula, write_csv


def show(v, fmt=""):
    """セルの値を、環境に左右されない文字列にする。"""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, dt.datetime):
        if v.microsecond >= 500000:
            v += dt.timedelta(seconds=1)
        v = v.replace(microsecond=0)
        return v.strftime("%Y-%m-%d") if v.time() == dt.time() else v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, dt.time):
        return v.strftime("%H:%M:%S")
    if isinstance(v, dt.timedelta):
        s = round(v.total_seconds())
        return f"{s // 3600}:{s % 3600 // 60:02}:{s % 60:02}"
    if isinstance(v, (int, float)):
        if isinstance(v, float) and not math.isfinite(v):
            return str(v)
        if v == int(v) and abs(v) < 1e15:
            s = str(int(v))
            return s.zfill(len(fmt)) if re.fullmatch(r"0{2,}", fmt or "") and v >= 0 else s   # 00123 と見えている番号
        s = f"{v:.15g}"
        return format(__import__("decimal").Decimal(s), "f") if "e" in s else s
    return str(v)


def check(path):
    """開いてよいExcelかを確かめ、"xls" か "xlsx" を返す。"""
    with open(path, "rb") as r:
        head = r.read(8)
    if path.suffix.lower() == ".xls" and head[:4] != b"PK\x03\x04":
        return "xls"
    if head == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise UserError(f"{path.name}: パスワードなどで保護されているため開けません。解除してから出してください。")
    try:
        with zipfile.ZipFile(path) as z:
            size = sum(i.file_size for i in z.infolist())
    except Exception as e:
        raise broken(path, e)
    if size > 1 << 30:
        raise UserError(f"{path.name}: 中身が大きすぎます(展開後1GB超)。")
    return "xlsx"


def broken(path, e):
    log_error("excel読み込み", e)
    return UserError(f"{path.name}: Excelとして開けません。")


def load(path):
    """[(シート名, 非表示か, {(行,列): 文字列}, 結合[(r1,c1,r2,c2)], 非表示行, 非表示列, 未計算の式の数)] を返す。"""
    if check(path) == "xls":
        import xlrd
        try:
            wb = xlrd.open_workbook(str(path), formatting_info=True)
        except xlrd.XLRDError as e:
            raise UserError(f"{path.name}: " + ("パスワード付きのため開けません。解除してから出してください。" if "encrypt" in str(e).lower() else "Excelとして開けません。"))
        out = []
        for ws in wb.sheets():
            cells = {}
            for r in range(ws.nrows):
                for c in range(ws.ncols):
                    x = ws.cell(r, c)
                    if x.ctype in (0, 6):
                        continue
                    v, fmt = x.value, wb.format_map[wb.xf_list[x.xf_index].format_key].format_str
                    if x.ctype == 3:
                        try:
                            v = xlrd.xldate_as_datetime(v, wb.datemode) if v >= 1 else (dt.datetime(2000, 1, 1) + dt.timedelta(days=v)).time()
                        except (OverflowError, ValueError):
                            pass
                    elif x.ctype == 4:
                        v = bool(v)
                    elif x.ctype == 5:
                        v = xlrd.error_text_from_code.get(v, "#ERR")
                    cells[r, c] = show(v, fmt)
            out.append((ws.name, ws.visibility != 0, cells, [(a, c, b - 1, d - 1) for a, b, c, d in ws.merged_cells],
                        {r for r, i in ws.rowinfo_map.items() if i.hidden}, {c for c, i in ws.colinfo_map.items() if i.hidden}, 0))
        return out
    import openpyxl
    from openpyxl.utils import column_index_from_string
    try:
        wb = openpyxl.load_workbook(path, data_only=True)
        fx = openpyxl.load_workbook(path)
    except Exception as e:
        raise broken(path, e)
    out = []
    for ws in wb.worksheets:
        cells = {(c.row - 1, c.column - 1): show(c.value, c.number_format) for c in ws._cells.values() if c.value is not None}
        raw = sum(1 for k, c in fx[ws.title]._cells.items() if c.data_type == "f" and ws._cells.get(k) is not None and ws._cells[k].value is None)
        hc = set()
        for k, d in ws.column_dimensions.items():
            if d.hidden:
                a = d.min or column_index_from_string(k)
                hc |= set(range(a - 1, min(d.max or a, 16384)))
        out.append((ws.title, ws.sheet_state != "visible", cells, [(m.min_row - 1, m.min_col - 1, m.max_row - 1, m.max_col - 1) for m in ws.merged_cells.ranges],
                    {k - 1 for k, d in ws.row_dimensions.items() if d.hidden}, hc, raw))
    return out


def extract(job, f, s, opts, manual):
    """load() の1シートから (見出し or None, 行のリスト) を取り出す。表がなければ None。"""
    title, hid, cells, merges, hrows, hcols, raw = s
    where = f"{f.name}「{title}」"
    if not cells:
        return None
    if hid and not opts["hidden"]:
        job.warn(f"{where}: 非表示のシートなので含めていません。")
        return None
    hidden_used = (hrows & {r for r, _ in cells}, hcols & {c for _, c in cells})
    if opts["hidden"]:
        if hid or any(hidden_used):
            job.warn(f"{where}: 画面では見えない" + ("シート" if hid else "行や列") + "も含めました。渡してよい内容か確かめてください。")
    else:
        if any(hidden_used):
            job.warn(f"{where}: 非表示の{len(hidden_used[0])}行、{len(hidden_used[1])}列を除きました。")
        cells = {k: v for k, v in cells.items() if k[0] not in hrows and k[1] not in hcols}
    if raw:
        job.warn(f"{where}: 計算結果が保存されていない式が{raw}か所あり、空欄になっています。Excelで開いて保存し直してから出してください。")
    err = sum(1 for v in cells.values() if re.fullmatch(r"#(N/A|REF!|VALUE!|DIV/0!|NAME\?|NUM!|NULL!)", v))
    if err:
        job.warn(f"{where}: #N/A などのエラー値が{err}か所あります。そのまま残しました。")

    def clean(v):
        if opts["narrow"]:
            v = re.sub(r"[！-～]", lambda m: chr(ord(m[0]) - 0xFEE0), v)
        return re.sub(r"\s*[\r\n]+\s*", " ", v).strip(" \t\u3000\u00a0") if opts["trim"] else v
    cells = {k: x for k, v in cells.items() if (x := clean(v)) != ""}
    if not cells:
        return None
    full = dict(cells)
    for r1, c1, r2, c2 in merges:
        if (r1, c1) in cells and (r2 - r1 + 1) * (c2 - c1 + 1) <= 200000:
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    if opts["hidden"] or (r not in hrows and c not in hcols):
                        full[r, c] = cells[r1, c1]
    by_row = {}
    for (r, c), v in full.items():
        by_row.setdefault(r, {})[c] = v
    c_lo, c_hi = min(c for _, c in cells), max(c for _, c in cells)
    rows = sorted(by_row)

    # 見出しの位置
    if manual:
        h1, h2 = int(manual[1]) - 1, int(manual[2] or manual[1]) - 1
        if h1 >= 0 and h1 not in by_row:
            job.warn(f"{where}: 指定された{h1 + 1}行目が空のため、見出しを自動で探しました。")
            h1 = h2 = None
    else:
        h1 = h2 = None
    if h1 is None:
        h1, h2 = find_header(by_row, rows, merges, cells)
    if h1 >= 0:
        top = [r for r in rows if r < h1]
        if top:
            txt = " / ".join(" ".join(dict.fromkeys(by_row[r].values())) for r in top)
            job.warn(f"{where}: 見出し({h1 + 1}行目)より上の{len(top)}行は表に入れていません: 「{txt[:80]}」")
    use = full if opts["fill"] else cells
    body_from = h2 + 1 if h1 >= 0 else rows[0]
    cols = list(range(c_lo, c_hi + 1))
    if not opts["hidden"]:
        cols = [c for c in cols if c not in hcols]
    if opts["blank"]:
        alive = {c for r, c in full if r >= (h1 if h1 >= 0 else 0)}
        cols = [c for c in cols if c in alive]
    header = None
    if h1 >= 0:
        header, seen = [], {}
        for n, c in enumerate(cols):
            parts = list(dict.fromkeys(v for r in range(h1, h2 + 1) if (v := full.get((r, c)))))
            name = "_".join(parts).replace("\n", " ") or f"列{n + 1}"
            seen[name] = seen.get(name, 0) + 1
            header.append(name if seen[name] == 1 else f"{name}_{seen[name]}")
    last = max(r for r, _ in cells)
    rng = [r for r in rows if r >= body_from] if opts["blank"] else [r for r in range(body_from, last + 1) if opts["hidden"] or r not in hrows]
    table = [[use.get((r, c), "") for c in cols] for r in rng]
    if opts["blank"]:
        table = [r for r in table if any(r)]
    tot = [r for r in table if any(re.fullmatch(r"(小|総|合)\s*計|合計.*", v) for v in r[:3])]
    if tot:
        job.warn(f"{where}: 「合計」などの行が{len(tot)}行あります。集計に使うときは二重に数えないよう注意してください。")
    return header, table


def find_header(by_row, rows, merges, cells):
    """横幅の6割以上が埋まり、実際のセルも半分以上ある最初の行を見出しとみなす。結合があれば段数を広げる。"""
    width = median(len(by_row[r]) for r in rows[:300])
    width = max(width, 2)
    h = None
    for r in rows[:40]:
        v = by_row[r]
        own = sum(1 for c in v if (r, c) in cells)          # 結合で広げた分を除いた実際のセル数
        if len(v) >= width * 0.6 and own >= max(2, math.ceil(width * 0.5)):
            h = r
            break
    if h is None:
        return -1, -1
    span = lambda r: [m for m in merges if m[0] <= r <= m[2] and (m[0], m[1]) in cells]
    group = lambda r: [m for m in span(r) if m[3] > m[1] and m[3] - m[1] + 1 <= width * 0.5]
    lo = hi = h
    while lo - 1 in by_row and len(group(lo - 1)) >= 2:      # 上の段に小分けの見出しがある
        lo -= 1
    for m in span(h):                                        # 縦に結合された見出し
        if m[2] > m[0]:
            lo, hi = min(lo, m[0]), max(hi, m[2]) if m[2] - m[0] <= 3 else hi
    if hi == h and group(h) and h + 1 in by_row and len(group(h)) >= 1:
        hi = h + 1
    return lo, hi


@register
class ExcelCsv(Tool):
    id = "excel"
    name = "ExcelをきれいなCSVにする"
    short = "ExcelをCSVに"
    group = "表とデータ"
    summary = "結合セル、2段の見出し、表の上のタイトル、空の行や列を整理し、1行1件のCSVにします。"
    accept = (".xlsx", ".xlsm", ".xls")
    trial = {}
    fields = (
        field("encoding", "CSVの文字コード", "select", "utf-8-sig", ENCODINGS[:3], notes=NOTES, topic="encoding"),
        field("delimiter", "値の区切り", "select", "comma", [("comma", "カンマ(CSV)"), ("tab", "タブ(TSV)")]),
        field("quote", "値を「\"」で囲む", "select", "minimal", QUOTES),
        field("header", "見出しの行", "text", "", help="空欄なら自動で探します。違っていたら、手順1の「中身を見る」で行番号を確かめ、「3」や、2段なら「3-4」のように行番号を入れてください。「0」は見出しなしです。"),
        field("fill", "結合セルの値を、結合していた全部のセルに入れる", "bool", True, advanced=True),
        field("blank", "空の行と列を取り除く", "bool", True, advanced=True),
        field("trim", "前後の空白と、セルの中の改行を取り除く", "bool", True, advanced=True),
        field("narrow", "全角の英数字を半角にする", "bool", False),
        field("hidden", "非表示のシート、行、列も含める", "bool", True),
    )

    def run(self, job, files, opts):
        made, tab = 0, opts["delimiter"] == "tab"
        ext = ".tsv" if tab else ".csv"
        m = re.fullmatch(r"\s*(\d+)\s*(?:[-~ー～]\s*(\d+))?\s*", unicodedata.normalize("NFKC", opts["header"]))
        if opts["header"].strip() and not m:
            raise UserError("「見出しの行」は、3 や 3-4 のように行番号で入れてください。")
        for i, f in enumerate(files):
            job.progress(i, len(files), f.name)
            try:
                sheets = load(f)
            except UserError as e:
                job.warn(str(e))
                continue
            many = sum(1 for s in sheets if s[2]) > 1
            for s in sheets:
                got = extract(job, f, s, opts, m)
                if not got:
                    continue
                header, table = got
                name = f"{f.stem}_{s[0]}{ext}" if many else f"{f.stem}{ext}"
                write_csv(job, name, header, table, opts["encoding"], "\t" if tab else ",", quote=opts["quote"])
                warn_formula(job, name, table)
                if job.preview is None:
                    job.preview = preview(header, table)
                made += 1
        if not made:
            raise UserError("CSVにできる表がありませんでした。" + (job.warnings[0] if job.warnings else ""))
        job.summary = f"{len(files)}ファイルから{made}個の{'TSV' if tab else 'CSV'}を作りました。"
        job.progress(len(files), len(files))
