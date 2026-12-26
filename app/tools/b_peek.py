"""選んだExcelとCSVの冒頭を、変換する前に見せる。"""
import csv
import io
from itertools import islice

from ..core import Tool, UserError, field, register
from ..textio import LABEL, delimiter_of, detect
from .b_excel_csv import broken, check, load, show

ROWS, COLS, CHARS, SHEETS = 10, 12, 80, 20


def sheet(name, rows, more=False, hidden=False):
    """rows は1行1列多く受け取り、続きがあるかを調べる。途中の空行は、行番号がずれないよう残す。"""
    more = more or len(rows) > ROWS
    wide = any(v != "" for r in rows[:ROWS] for v in r[COLS:])
    rows = [[v[:CHARS] for v in r[:COLS]] for r in rows[:ROWS]]
    while rows and not more and not any(rows[-1]):
        rows.pop()
    width = max((n for r in rows for n, v in enumerate(r, 1) if v), default=0)
    return dict(name=name, hidden=hidden, rows=[(r + [""] * width)[:width] for r in rows], more_rows=more, more_cols=wide)


def whole(data):
    """途中で切れたCSVを、最後の改行まで(なければ、読める最後の文字まで)にする。"""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" in data[:4096]:
        data = data[:len(data) // 2 * 2]
        while data and any(0xD8 <= b <= 0xDF for b in data[-2:]):      # 2つで1文字の途中かもしれないもの
            data = data[:-2]
        return data
    if (n := data.rfind(b"\n")) >= 0:
        return data[:n + 1]
    tries = [data[:len(data) - n] for n in range(4)]
    found = [detect(d)[0] for d in tries]
    for codec in ("iso2022_jp", "utf-8"):       # 途中で切れると、JISはASCIIに、UTF-8はShift_JISに見えることがある
        if codec in found:
            return tries[found.index(codec)]
    return next((d for d, codec in zip(tries, found) if codec), data)


def read_text(path, cut):
    data = path.read_bytes()
    if cut:
        data = whole(data)
    codec, sure = detect(data)
    if codec is None:
        raise UserError(f"{path.name}: 文字コードを判定できません。テキストではないか、途中で壊れています。")
    text = data.decode("utf-8-sig" if codec == "utf-8" else codec, "replace").lstrip("\ufeff")
    try:
        rows = list(islice(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter_of(path, text)), ROWS + 1))
    except csv.Error:
        raise UserError(f"{path.name}: 表として読めません。")
    return dict(encoding=None if codec == "ascii" else LABEL[codec], sure=sure, sheets=[sheet(path.stem, rows, cut)], more_sheets=0)


def read_excel(path):
    if check(path) == "xls":
        out = []
        found = load(path)
        for name, hidden, cells, *_ in found[:SHEETS]:
            last = max((r for r, _ in cells), default=-1)
            out.append(sheet(name, [[cells.get((r, c), "") for c in range(COLS + 1)] for r in range(min(last, ROWS) + 1)], hidden=hidden))
        return dict(encoding=None, sure=True, sheets=out, more_sheets=max(len(found) - SHEETS, 0))
    import openpyxl
    wb = None
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)     # 冒頭だけなら、大きなファイルでもすぐ読める
        out = []
        for ws in wb.worksheets[:SHEETS]:
            ws.reset_dimensions()           # 書かれている表の大きさは、間違っていることがある
            rows = [[show(c.value, getattr(c, "number_format", "")) for c in r] for r in ws.iter_rows(max_row=ROWS + 1, max_col=COLS + 1)]
            out.append(sheet(ws.title, rows, hidden=ws.sheet_state != "visible"))
        return dict(encoding=None, sure=True, sheets=out, more_sheets=max(len(wb.worksheets) - SHEETS, 0))
    except Exception as e:
        raise broken(path, e)
    finally:
        if wb:
            wb.close()                      # 開いたままだと、Windowsで原本を消せない


@register
class Peek(Tool):
    id = "peek"
    name = "ファイルの中身"
    hidden = True
    queue = "quick"
    accept = (".xlsx", ".xlsm", ".xls", ".csv", ".tsv")
    fields = (field("cut", "先頭だけを送った", "bool", False),)

    def run(self, job, files, opts):
        if len(files) != 1:
            raise UserError("中身を見られるのは、1件ずつです。")
        f = files[0]
        got = read_text(f, opts["cut"]) if f.suffix.lower() in (".csv", ".tsv") else read_excel(f)
        job.preview = dict(kind="peek", **got)
