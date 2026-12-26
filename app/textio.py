"""文字コードの判定・変換と、CSV/Excelの書き出し。"""
import csv
import io
import re

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .core import UserError

ENCODINGS = [("utf-8-sig", "UTF-8(BOM付き、Excelで直接開ける)"), ("utf-8", "UTF-8(BOMなし)"),
             ("cp932", "Shift_JIS(Windows拡張、CP932)"), ("euc_jp", "EUC-JP"),
             ("iso2022_jp", "JIS(ISO-2022-JP)"), ("utf-16", "UTF-16(BOM付き)")]
LABEL = {"utf-8-sig": "UTF-8(BOM付き)", "utf-8": "UTF-8", "cp932": "Shift_JIS", "euc_jp": "EUC-JP",
         "iso2022_jp": "JIS", "utf-16": "UTF-16", "utf-16-le": "UTF-16LE", "utf-16-be": "UTF-16BE", "ascii": "ASCII"}

# Unicodeの似た文字違いでShift_JIS等に変換できないものは、見た目が同じ文字へ寄せる
csv.field_size_limit(1 << 30)          # 既定の13万文字では、長い備考欄で止まる
_NEAR = {"cp932": {"\u301c": "\uff5e", "\u2212": "\uff0d", "\u2014": "\u2015", "\u2016": "\u2225",
                   "\u00a2": "\uffe0", "\u00a3": "\uffe1", "\u00ac": "\uffe2", "\u00a0": " ", "\u00a5": "\uffe5"}}
_NEAR["euc_jp"] = _NEAR["iso2022_jp"] = {"\uff5e": "\u301c", "\uff0d": "\u2212", "\u2015": "\u2014",
                                         "\u2225": "\u2016", "\u00a0": " ", "\u00a5": "\uffe5"}


def _score(text):
    """日本語らしさ。取り違えると半角カナや珍しい記号が増えることを利用する。"""
    good = bad = 0
    for c in text[:200000]:
        o = ord(c)
        if o < 0x80:
            continue
        if 0x3040 <= o <= 0x30FF or 0x3000 <= o <= 0x3002:
            good += 2
        elif 0x4E00 <= o <= 0x9FFF or 0xFF01 <= o <= 0xFF5E:
            good += 1
        elif 0xFF61 <= o <= 0xFF9F:
            bad += 0.6
        else:
            bad += 1
    return (good - bad) / max(good + bad, 1)


def detect(data):
    """(codec, 確からしいか) を返す。判定できなければ (None, False)。"""
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig", True
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16", True
    if b"\x00" in data[:4096]:
        head = data[:4096]
        even, odd = head[0::2].count(0), head[1::2].count(0)
        for codec, ok in (("utf-16-le", odd > even * 4), ("utf-16-be", even > odd * 4)):
            if ok:
                try:
                    data.decode(codec)
                    return codec, False
                except UnicodeDecodeError:
                    pass
        return None, False
    if b"\x1b$" in data or b"\x1b(" in data:
        try:
            data.decode("iso2022_jp")
            return "iso2022_jp", True
        except UnicodeDecodeError:
            pass
    if data.isascii():
        return "ascii", True
    try:
        data.decode("utf-8")
        return "utf-8", True
    except UnicodeDecodeError:
        pass
    found = []
    for codec in ("cp932", "euc_jp"):
        try:
            found.append((_score(data.decode(codec)), codec))
        except UnicodeDecodeError:
            pass
    if not found:
        return None, False
    found.sort(reverse=True)
    sure = len(found) == 1 or found[0][0] - found[1][0] > 0.3
    return found[0][1], sure


def encode_text(text, codec, on_error="stop"):
    """(bytes, 似た文字に置換した数, 変換できない文字の一覧[(行, 文字)]) を返す。"""
    if codec.startswith("utf"):
        if any(0xD800 <= ord(c) <= 0xDFFF for c in text):
            text = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
        return text.encode(codec), 0, []
    near = _NEAR.get(codec, {})
    try:
        return text.encode(codec), 0, []
    except UnicodeEncodeError:
        pass
    out, lost, swapped, line = [], [], 0, 1
    for c in text:
        if c == "\n":
            line += 1
        try:
            c.encode(codec)
            out.append(c)
            continue
        except UnicodeEncodeError:
            pass
        if c in near:
            out.append(near[c])
            swapped += 1
        else:
            lost.append((line, c))
            out.append("〓" if on_error != "ref" else f"&#x{ord(c):X};")
    return "".join(out).encode(codec), swapped, lost


def describe_lost(lost):
    seen = {}
    for line, c in lost:
        seen.setdefault(c, []).append(line)
    parts = [f"「{c}」(U+{ord(c):04X}、{ls[0]}行目{'ほか' + str(len(ls) - 1) + 'か所' if len(ls) > 1 else ''})"
             for c, ls in list(seen.items())[:8]]
    return "、".join(parts) + (" ほか" if len(seen) > 8 else "")


def read_csv(path):
    """(行のリスト, 文字コード, 文字コードが確かか, 区切り, 改行)。読めなければ UserError。空の行は除く。"""
    data = path.read_bytes()
    codec, sure = detect(data)
    if codec is None:
        raise UserError(f"{path.name}: 文字コードを判定できません。テキストではないか、途中で壊れています。")
    text = data.decode("utf-8-sig" if codec == "utf-8" else codec).lstrip("\ufeff")
    head = text[:text.find("\n")] if "\n" in text else text
    delimiter = "\t" if path.suffix.lower() == ".tsv" else max(",\t;", key=head.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    try:
        rows = [r for r in reader if r]
    except csv.Error:
        raise UserError(f"{path.name}: {reader.line_num}行目付近の「\"」の対応が正しくないため、読めません。")
    return rows, codec, sure, delimiter, "\r\n" if "\r\n" in text else "\n"


def write_csv(job, name, header, rows, codec="utf-8-sig", delimiter=",", newline="\r\n"):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delimiter, lineterminator=newline)
    if header:
        w.writerow(header)
    w.writerows(rows)
    data, swapped, lost = encode_text(buf.getvalue(), codec)
    if swapped:
        job.warn(f"{name}: 「～」「－」など、見た目が同じ別の文字に{swapped}か所置き換えました。")
    if lost:
        job.warn(f"{name}: {LABEL[codec]}にない文字を〓に置き換えました: {describe_lost(lost)}。残したいときはUTF-8を選んでください。")
    p = job.out(name)
    p.write_bytes(data)
    return p


_NUM = re.compile(r"-?(0|[1-9]\d*)(\.\d+)?")


def to_number(v):
    """先頭0の番号や16桁以上は文字のまま残す(Excelで化けるため)。"""
    if isinstance(v, str) and _NUM.fullmatch(v) and sum(c.isdigit() for c in v) <= 15:
        return float(v) if "." in v else int(v)
    return v


def write_xlsx(job, name, sheets, numbers=False):
    """sheets: [(シート名, 見出し or None, 行のリスト)]"""
    wb = Workbook(write_only=True)
    used, cut = set(), 0
    for title, header, rows in sheets:
        width = max([len(header or [])] + [len(r) for r in rows] + [1])
        if len(rows) + 1 > 1048576 or width > 16384:
            raise UserError(f"Excelの上限(1,048,576行、16,384列)を超えます({len(rows):,}行、{width:,}列)。CSVを選んでください。")
        base = re.sub(r"[\[\]:*?/\\']", "_", title)[:28] or "Sheet"
        t, n = base, 2
        while t.lower() in used:
            t, n = f"{base[:25]}_{n}", n + 1
        used.add(t.lower())
        ws = wb.create_sheet(t)
        for i in range(width):
            col = [str(header[i])] if header and i < len(header) else []
            col += [str(r[i]) for r in rows[:200] if i < len(r) and r[i] is not None]
            longest = max((sum(2 if ord(c) > 0xFF else 1 for c in s.split("\n")[0][:60]) for s in col), default=8)
            ws.column_dimensions[get_column_letter(i + 1)].width = min(max(longest + 2, 8), 60)
        if header:
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = f"A1:{get_column_letter(len(header))}{len(rows) + 1}"
            line = []
            for h in header:
                c = WriteOnlyCell(ws, ILLEGAL_CHARACTERS_RE.sub("", str(h)))
                c.data_type = "s"
                c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="DCE8EE")
                line.append(c)
            ws.append(line)
        for r in rows:
            line = []
            for v in r:
                if numbers:
                    v = to_number(v)
                if isinstance(v, str):
                    v = ILLEGAL_CHARACTERS_RE.sub("", v)
                    if len(v) > 32767:
                        v, cut = v[:32767], cut + 1
                    c = WriteOnlyCell(ws, v)
                    c.data_type = "s"           # 「=」で始まる値も式にせず文字として書く
                    if "\n" in v:
                        c.alignment = Alignment(wrap_text=True, vertical="top")
                    line.append(c)
                else:
                    line.append(v)
            ws.append(line)
    if cut:
        job.warn(f"{name}: Excelの1セルの上限(32,767文字)を超えた{cut}セルを途中で切りました。全文が必要ならCSVを選んでください。")
    p = job.out(name)
    wb.save(p)
    return p


def warn_formula(job, name, rows):
    n = sum(1 for r in rows for v in r if isinstance(v, str) and (v[:1] in "=@" and len(v) > 1 or re.match(r"[+\-][A-Za-z(]", v)))
    if n:
        job.warn(f"{name}: 「=」「@」などで始まる値が{n}か所あります。CSVをExcelで開くと式として扱われるので、出所が不明なデータはExcel形式で受け取ってください。")


def preview(header, rows, limit=8, cols=12):
    f = lambda v: "" if v is None else str(v)[:80]
    return dict(kind="table", header=[f(h) for h in (header or [])[:cols]], rows=[[f(v) for v in r[:cols]] for r in rows[:limit]],
                more_rows=max(len(rows) - limit, 0), more_cols=max(max([len(header or [])] + [len(r) for r in rows[:limit]]) - cols, 0))
