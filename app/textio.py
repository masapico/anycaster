"""文字コードの判定・変換と、CSV/Excelの書き出し。"""
import csv
import io
import re
import unicodedata

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .core import UserError

# 画面で選べるもの。EUC-JPは選べないが、届いたファイルを読むことと、そのまま返すことはできる
ENCODINGS = [("utf-8-sig", "Excelで開く(UTF-8、BOM付き)"), ("utf-8", "ほかのシステムやAIに渡す(UTF-8、BOMなし)"),
             ("cp932", "古いWindowsのシステムに渡す(Shift_JIS、CP932)"),
             ("iso2022_jp", "指定されたときだけ使う(JIS、ISO-2022-JP)"), ("utf-16", "指定されたときだけ使う(UTF-16、BOM付き)")]
QUOTES = [("minimal", "必要な値だけ囲む(カンマや改行などを含むもの)"), ("all", "すべての値を囲む")]
_CHECK = "異体字、外字、絵文字などは失われるか、違う字に見えることがあります。氏名や地名では特に注意してください。渡す先の指定がなければ、UTF-8を選んでください。"
NOTES = {"cp932": _CHECK, "iso2022_jp": "「髙」「﨑」「㈱」「①」なども失われます。" + _CHECK}
LABEL = {"utf-8-sig": "UTF-8(BOM付き)", "utf-8": "UTF-8", "cp932": "Shift_JIS", "euc_jp": "EUC-JP",
         "iso2022_jp": "JIS", "utf-16": "UTF-16", "utf-16-le": "UTF-16LE", "utf-16-be": "UTF-16BE", "ascii": "ASCII"}

# Unicodeの似た文字違いでShift_JIS等に変換できないものは、見た目が同じ文字へ寄せる
csv.field_size_limit(1 << 30)          # 既定の13万文字では、長い備考欄で止まる
_NEAR = {"cp932": {"\u301c": "\uff5e", "\u2212": "\uff0d", "\u2014": "\u2015", "\u2016": "\u2225",
                   "\u00a2": "\uffe0", "\u00a3": "\uffe1", "\u00ac": "\uffe2", "\u00a0": " ", "\u00a5": "\uffe5"}}
_NEAR["euc_jp"] = _NEAR["iso2022_jp"] = {"\uff5e": "\u301c", "\uff0d": "\u2212", "\u2014": "\u2015", "\u2225": "\u2016", "\uffe0": "\u00a2",
                                         "\uffe1": "\u00a3", "\uffe2": "\u00ac", "\u00a0": " ", "\u00a5": "\uffe5"}
_VS = "\ufe00-\ufe0f\U000e0100-\U000e01ef"       # 直前の字の字形を指定する、見えない文字
_MARK = "\u0300-\u036f\u3099\u309a"              # 直前の字に重ねる濁点など
_UNIT = re.compile(f"[^{_VS}{_MARK}\n](?:[{_VS}{_MARK}]|\u200d[^{_VS}{_MARK}\n])+|.", re.S)      # U+200D は絵文字どうしをつなぐ
_PRIVATE = re.compile("[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]")       # 外字の置き場所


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


def _can(s, codec):
    try:
        s.encode(codec)
        return True
    except UnicodeEncodeError:
        return False


def encode_text(text, codec, on_error="stop"):
    """(bytes, 似た文字に置換した数, 失われる文字の一覧[(行, 文字, 置き換えた後)]) を返す。
    「文字」は、字形の指定などがつくと2文字以上になる。"""
    if codec.startswith("utf"):
        if any(0xD800 <= ord(c) <= 0xDFFF for c in text):
            text = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
        return text.encode(codec), 0, []
    near = _NEAR.get(codec, {})
    swapped = 0
    if codec == "euc_jp":                   # Pythonは「¥」を黙って「\\」にするため、先に置き換える
        swapped = text.count("\u00a5")
        text = text.replace("\u00a5", near["\u00a5"])
    if _can(text, codec):
        return text.encode(codec), swapped, []
    gone = lambda c: "〓" if on_error != "ref" else f"&#x{ord(c):X};"
    out, lost, line = [], [], 1
    known = {}                              # 同じ字を何度も調べない
    for m in _UNIT.finditer(text):
        u = m[0]
        if u == "\n":
            line += 1
        if u not in known:
            known[u] = _fit(u, codec, near, gone)
        new, swap, bad = known[u]
        out.append(new)
        swapped += swap
        if bad:
            lost.append((line, u, new))
    return "".join(out).encode(codec), swapped, lost


def _fit(u, codec, near, gone):
    """1字ぶんを codec で書ける形にする。(書ける文字, 似た文字に替えたか, 失われたか)"""
    if _can(u, codec):
        return u, 0, False
    if len(u) == 1:
        return (near[u], 1, False) if u in near else (gone(u), 0, True)
    joined = unicodedata.normalize("NFC", u)    # 「か」+濁点は「が」にする。元の字が別の字に変わる合成はしない
    if len(joined) == 1 and _can(joined, codec):
        return joined, 1, False
    base, marks = u[0], u[1:]
    new = base if _can(base, codec) else near.get(base) or gone(base)
    if gone(marks[0]) != "〓":                  # 参照の形なら、字形の指定も残せる
        return new + "".join(c if _can(c, codec) else gone(c) for c in marks), 0, True
    rest = "".join(c if _can(c, codec) else "〓" for c in marks if not re.match(f"[{_VS}]", c))
    return new + ("" if new == "〓" else rest), 0, True


def describe_lost(lost):
    seen = {}
    for line, c, _ in lost:
        seen.setdefault(c, []).append(line)
    parts = [f"「{c}」({_code(c)}、{ls[0]}行目{'ほか' + str(len(ls) - 1) + 'か所' if len(ls) > 1 else ''})"
             for c, ls in list(seen.items())[:8]]
    return "、".join(parts) + (" ほか" if len(seen) > 8 else "")


def _code(s):
    return "+".join(f"U+{ord(c):04X}" for c in s)


def _kind(s):
    if _PRIVATE.search(s):
        return "外字"
    o = ord(s[0])
    if 0x1F000 <= o <= 0x1FAFF or 0x2600 <= o <= 0x27BF or o == 0x200D:
        return "絵文字"
    return "異体字" if re.search(f"[{_VS}]", s) else "そのほか"


def encode_file(job, name, text, codec, on_error="geta", hint=""):
    """encode_text をして、置き換えや失われた文字を job に知らせる。on_error が stop で失われる文字があれば None を返す。"""
    data, swapped, lost = encode_text(text, codec, on_error)
    if lost:
        job.lose(LABEL[codec], [dict(file=name, line=n, char=c, code=_code(c), kind=_kind(c), to=None if on_error == "stop" else new) for n, c, new in lost])
        what = describe_lost(lost)
        if on_error == "stop":
            job.warn(f"{name}: {LABEL[codec]}にない文字があるため、変換していません: {what}")
            return None
        job.shown = lambda s: encode_text(s, codec, on_error)[0].decode(codec)
        job.warn(f"{name}: {LABEL[codec]}にない文字を{'〓などに' if on_error == 'geta' else ''}置き換えました: {what}{hint}")
    if swapped:
        job.warn(f"{name}: 「～」「－」など、見た目が同じ別の文字に{swapped}か所置き換えました。")
    kept = _PRIVATE.findall(data.decode(codec)) if _PRIVATE.search(text) else []
    if kept:
        job.warn(f"{name}: 外字が{len(kept)}か所あります。外字を登録したPC以外では、違う字や空白に見えることがあります。渡す先で確かめてください。")
    return data


def delimiter_of(path, text):
    """1行目に多く出てくるものを区切りとみなす。"""
    head = text[:text.find("\n")] if "\n" in text else text
    return "\t" if path.suffix.lower() == ".tsv" else max(",\t;", key=head.count)


def read_csv(path):
    """(行のリスト, 文字コード, 文字コードが確かか, 区切り, 改行)。読めなければ UserError。空の行は除く。"""
    data = path.read_bytes()
    codec, sure = detect(data)
    if codec is None:
        raise UserError(f"{path.name}: 文字コードを判定できません。テキストではないか、途中で壊れています。")
    text = data.decode("utf-8-sig" if codec == "utf-8" else codec).lstrip("\ufeff")
    delimiter = delimiter_of(path, text)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    try:
        rows = [r for r in reader if r]
    except csv.Error:
        raise UserError(f"{path.name}: {reader.line_num}行目付近の「\"」の対応が正しくないため、読めません。")
    return rows, codec, sure, delimiter, "\r\n" if "\r\n" in text else "\n"


def write_csv(job, name, header, rows, codec="utf-8-sig", delimiter=",", newline="\r\n", quote="minimal"):
    """quote: QUOTES のどれか"""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delimiter, lineterminator=newline, quoting=csv.QUOTE_ALL if quote == "all" else csv.QUOTE_MINIMAL)
    if header:
        w.writerow(header)
    w.writerows(rows)
    data = encode_file(job, name, buf.getvalue(), codec, hint="。残したいときはUTF-8を選んでください。")
    p = job.out(name)
    p.write_bytes(data)
    if job.raw is None:
        job.raw = raw_head(p.name, data, codec, delimiter)
    return p


def raw_head(name, data, codec, delimiter, limit=10, chars=4000, size=1 << 16):
    """書き出したファイルの冒頭を、区切りや「"」が見える文字のままで返す。"""
    text = data[:size].decode(codec, "ignore")
    lines = re.split(r"\r\n|\n", text)
    if not lines[-1]:
        lines.pop()
    head = "\n".join(lines[:limit])
    return dict(name=name, encoding=LABEL[codec], delimiter="tab" if delimiter == "\t" else "comma" if delimiter == "," else delimiter,
                text=head[:chars], more=len(data) > size or len(lines) > limit or len(head) > chars)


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
            raise UserError(f"Excelの上限(1,048,576行、16,384列)を超えます({len(rows):,}行、{width:,}列)。CSVを選んでください。", "上限")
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
        job.warn(f"{name}: Excelの1セルの上限(32,767文字)を超えた{cut}セルを途中で切りました。全文が必要ならCSVを選んでください。", "上限")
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
