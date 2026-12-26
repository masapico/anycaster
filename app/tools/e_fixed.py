"""固定長ファイルを、定義ファイル(項目名と桁数)に従って、種別ごとの表にする。"""
import re
import unicodedata

from ..core import Tool, UserError, field, register
from ..textio import ENCODINGS, NOTES, QUOTES, detect, preview, read_csv, to_number, warn_formula, write_csv, write_xlsx
from .b_excel_csv import load
from .e_table import names

DATA, LAYOUT = (".txt", ".dat", ".fix", ".asc"), (".csv", ".xlsx", ".xlsm", ".xls")
COLUMNS = {"種別": "kind", "レコード種別": "kind", "判定": "key", "判定値": "key", "項目名": "name", "項目": "name",
           "桁数": "width", "桁": "width", "バイト数": "width", "長さ": "width", "型": "type", "小数": "point", "小数桁": "point", "小数桁数": "point"}
FIRST, LAST = "先頭行", "最終行"
OTHER = "判定できない行"
_SPACE = " \u3000"
_PAD = "\uffff"                         # 全角の2桁目に置く印。文字としては使われない
_WIDE = re.compile("[^\x00-\x80\xa0\uff61-\uff9f\uf8f0-\uf8f3]")      # Shift_JISで2バイトになるもの
_HALF = str.maketrans("０１２３４５６７８９＋－．", "0123456789+-.")
_NUMBER = re.compile(r"([+-]?)([0-9]+)(?:\.([0-9]+))?([+-]?)")


class Kind:
    """1つの種別。items: [(項目名, 始まり, 終わり, 数値か, 小数の桁数)]、keys: [(始まり, 終わり, 合う値)]"""
    def __init__(self, name):
        self.name, self.items, self.keys, self.place, self.conds, self.size = name, [], [], set(), [], 0

    def fits(self, cells, first, last):
        return (FIRST not in self.place or first) and (LAST not in self.place or last) and all(
            take(cells, a, b).strip(_SPACE) in want for a, b, want in self.keys)


def plain(v):
    return unicodedata.normalize("NFKC", v).strip()


# ---- 定義 ----
def grids(f):
    """定義ファイルの中の表を [(シート名, 行のリスト)] で返す。"""
    if f.suffix.lower() == ".csv":
        return [("", read_csv(f)[0])]
    out = []
    for name, hidden, cells, *_ in load(f):
        if cells and not hidden:
            width = max(c for _, c in cells) + 1
            out.append((name, [[cells.get((r, c), "") for c in range(width)] for r in sorted({r for r, _ in cells})]))
    return out


def read_layout(job, f):
    found = []
    for title, rows in grids(f):
        for n, r in enumerate(rows):
            at = {}
            for c, v in enumerate(r):
                if key := COLUMNS.get(re.sub(r"\s", "", plain(v))):
                    at.setdefault(key, c)
            if "name" in at and "width" in at:
                found.append((title, at, rows[n + 1:]))
                break
    if not found:
        raise UserError(f"{f.name}: 定義ファイルとして読めません。「項目名」と「桁数」の見出しがある表にしてください。書き方とひな形は「使い方とヘルプ」にあります。")
    title, at, rows = found[0]
    if len(found) > 1:
        job.warn(f"{f.name}: 定義の表が{len(found)}シートにあります。最初の「{title}」だけを使いました。")
    kinds, name = {}, "データ"
    for r in rows:
        get = lambda k: r[at[k]].strip() if k in at and at[k] < len(r) else ""
        name = get("kind") or name
        item, width = get("name"), plain(get("width"))
        if not item and not width:
            continue
        kind = kinds.setdefault(name, Kind(name))
        where = f"{f.name}: 「{name}」の{len(kind.items) + 1}番目の項目「{item}」"
        if not re.fullmatch(r"0*[1-9][0-9]{0,5}", width):
            raise UserError(f"{where}の桁数が正しくありません({width or '空欄'})。1以上の数字で入れてください。")
        type_, point = plain(get("type")) or "文字", plain(get("point")) or "0"
        if type_ not in ("文字", "数値"):
            raise UserError(f"{where}の型「{type_}」は使えません。「文字」か「数値」にしてください。")
        if not re.fullmatch(r"[0-9]{1,2}", point):
            raise UserError(f"{where}の小数が正しくありません({point})。小数点より下の桁数を数字で入れてください。")
        if int(point) and type_ == "文字":
            raise UserError(f"{where}に小数の桁数があります。型を「数値」にしてください。")
        a, b = kind.size, kind.size + int(width)
        kind.items.append((item, a, b, type_ == "数値", int(point)))
        kind.size = b
        if key := get("key"):
            if key in (FIRST, LAST):
                kind.place.add(key)
                kind.conds.append(key)
            else:                               # Excelが 01 を 1 にしていても合うようにする
                kind.keys.append((a, b, {key, key.zfill(b - a)} if re.fullmatch("[0-9]+", key) else {key}))
                kind.conds.append(f"{a + 1}桁目から{b - a}桁が「{key}」")
    if not kinds:
        raise UserError(f"{f.name}: 定義に項目がありません。")
    rest = [k.name for k in kinds.values() if not k.conds]
    if len(rest) > 1:
        raise UserError(f"{f.name}: 「判定」のない種別が{len(rest)}つあります({'、'.join(rest)})。見分けられるのは1つまでです。区分の値か、「{FIRST}」「{LAST}」を入れてください。")
    return list(kinds.values())


# ---- データ ----
def decode(job, f, codec):
    data = f.read_bytes()
    if codec == "auto":
        codec = detect(data)[0]
        if codec in (None, "utf-8", "euc_jp"):      # 半角カナだけの短いデータは、UTF-8やEUC-JPとしても読めてしまう
            guess, codec = codec, "cp932"
            try:
                text = data.decode("utf-8")
                if data.isascii() or any(c >= "\u0800" for c in text):
                    codec = "utf-8"
            except UnicodeDecodeError:
                pass
            if codec == "cp932" and guess in ("utf-8", "euc_jp"):
                try:
                    data.decode("cp932")
                    job.warn(f"{f.name}: Shift_JISとして読みましたが、確実ではありません。文字化けしていないか確かめてください。")
                except UnicodeDecodeError:
                    codec = guess
    try:
        return data.decode("utf-8-sig" if codec == "utf-8" else codec).lstrip("\ufeff")
    except UnicodeDecodeError as e:
        if codec.startswith("utf-16"):
            raise UserError(f"{f.name}: 文字コードを判定できません。途中で壊れているおそれがあります。")
        line = data[:e.start].count(b"\n") + 1
        raise UserError(f"{f.name}: {'UTF-8' if codec == 'utf-8' else 'Shift_JIS'}として読めない文字が{line}行目にあります。文字コードが違うか、途中で壊れています。汎用機(EBCDIC)のファイルは読めません。")


def take(cells, a, b):
    return cells[a:b].replace(_PAD, "")


def number(s, point):
    """「0000012345」「123-」などを、ふつうの書き方の数字にする。数字でなければ None。"""
    m = _NUMBER.fullmatch(s.translate(_HALF).strip(_SPACE))
    if not m or m[1] and m[4]:
        return None
    whole, low = m[2], m[3]
    if low is None and point:                   # 小数点が書かれていれば、その位置に従う
        whole = whole.zfill(point + 1)
        whole, low = whole[:-point], whole[-point:]
    v = (whole.lstrip("0") or "0") + (f".{low}" if low else "")
    return "-" + v if "-" in (m[1], m[4]) and re.search("[1-9]", v) else v


def at_lines(ns):
    return f"{len(ns):,}行({'、'.join(map(str, ns[:5]))}{'…' if len(ns) > 5 else ''}行目)"


def split(job, f, kinds, opts):
    """[(種別の名前, 見出し, 行のリスト)] を、定義の順で返す。数値の項目は、数字の文字列を Num で包む。"""
    text = re.sub(r"\x1a[\r\n]*\Z", "", decode(job, f, opts["from"]))       # 0x1A は昔の「ファイルの終わり」の印
    lines = [(n, s) for n, s in enumerate((x.removesuffix("\r") for x in text.split("\n")), 1) if s]
    if not lines:
        raise UserError(f"{f.name}: 中身が空です。")
    wide = opts["unit"] == "width"
    spread = lambda s: _WIDE.sub(lambda m: m[0] + _PAD, s) if wide and not s.isascii() else s
    if len(lines) == 1 and len(spread(lines[0][1])) >= 2 * max(k.size for k in kinds):
        raise UserError(f"{f.name}: 改行がなく、全体が1行につながっています。1件ごとに改行のあるファイルにしてください。")
    order = sorted(kinds, key=lambda k: 0 if k.place else 1 if k.keys else 2)
    got = {k.name: [] for k in kinds}
    extra, other, short, long_, broken, bad = {}, [], {}, {}, {}, {}
    for i, (n, s) in enumerate(lines):
        if i % 5000 == 0:
            job.progress(job.done, job.total, f"{f.name} {i:,}行目")
        cells = spread(s)
        k = next((k for k in order if k.fits(cells, i == 0, i == len(lines) - 1)), None)
        if k is None:
            other.append([str(n), s])
            continue
        row = [str(n)] if opts["line"] else []
        for name, a, b, num, point in k.items:
            v = take(cells, a, b)
            if cells[b:b + 1] == _PAD:
                broken.setdefault((k.name, name), []).append(n)
            if num and v.strip(_SPACE):
                x = number(v, point)
                if x is None:
                    bad.setdefault((k.name, name), []).append(n)
                else:
                    row.append(Num(x))
                    continue
            row.append(v.rstrip(_SPACE) if opts["trim"] or num else v)
        if len(cells) < k.size:
            short.setdefault(k.name, []).append(n)
        elif len(cells) > k.size:
            long_.setdefault(k.name, []).append(n)
            if (rest := take(cells, k.size, None)).strip(_SPACE):
                extra.setdefault(k.name, {})[len(got[k.name])] = rest
        got[k.name].append(row)
    if len(other) == len(lines):
        want = "、".join(f"{k.name}は{'かつ'.join(k.conds)}" for k in kinds)
        raise UserError(f"{f.name}: どの行も、定義の「判定」に合いません。判定: {want}。{lines[0][0]}行目の冒頭: 「{lines[0][1][:30]}」")
    size = {k.name: k.size for k in kinds}
    for name, ns in short.items():
        job.warn(f"{f.name}: 「{name}」の長さが、定義の合計({size[name]}桁)より短い行が{at_lines(ns)}あります。足りない桁は空白とみなしました。")
    for name, ns in long_.items():
        job.warn(f"{f.name}: 「{name}」の長さが、定義の合計({size[name]}桁)より長い行が{at_lines(ns)}あります。" + ("余りは「(余り)」の列に入れました。" if name in extra else "余りは空白だけでした。"))
    for (name, item), ns in broken.items():
        job.warn(f"{f.name}: 「{name}」の「{item}」の終わりが、全角文字の途中になる行が{at_lines(ns)}あります。桁数が正しいか確かめてください。")
    for (name, item), ns in bad.items():
        job.warn(f"{f.name}: 「{name}」の「{item}」に、数値として読めない値が{at_lines(ns)}あります。元の文字のまま残しました。")
    if other:
        job.warn(f"{f.name}: どの種別にも当てはまらない行が{at_lines([r[0] for r in other])}あります。「{OTHER}」に分けて残しました。")
    out = []
    for k in kinds:
        rows = got[k.name]
        if not rows:
            job.warn(f"{f.name}: 「{k.name}」の行が1件もありません。")
            continue
        head = (["元の行"] if opts["line"] else []) + [x[0] for x in k.items]
        if k.name in extra:
            head.append("(余り)")
            for i, r in enumerate(rows):
                r.append(extra[k.name].get(i, ""))
        out.append((k.name, names(head, len(head)), rows))
    if other:
        out.append((OTHER, ["元の行", "内容"], other))
    return out


class Num(str):
    """数値の項目の値。Excelには数値で入れる。"""


@register
class Fixed(Tool):
    id = "fixed"
    name = "固定長ファイルを表にする"
    short = "固定長を表に"
    group = "表とデータ"
    summary = "項目名と桁数を書いた定義ファイル(CSVかExcel)を一緒に入れると、ヘッダー、データ、フッターを分けて表にします。"
    topic = "fixed"
    accept = DATA + LAYOUT
    fields = (
        field("to", "受け取る形式", "select", "xlsx", [("xlsx", "Excel(種別ごとに1シート)"), ("csv", "CSV(種別ごとに1ファイル)")], topic="data"),
        field("encoding", "CSVの文字コード", "select", "utf-8-sig", ENCODINGS[:3], when={"to": ["csv"]}, notes=NOTES, topic="encoding"),
        field("quote", "値を「\"」で囲む", "select", "minimal", QUOTES, when={"to": ["csv"]}),
        field("line", "元の行番号の列をつける", "bool", True, help="種別を分けた後も、元のファイルでの順番が分かります。"),
        field("trim", "項目の後ろの空白を取り除く", "bool", True),
        field("from", "元の文字コード", "select", "auto", [("auto", "自動で判定"), ("cp932", "Shift_JIS"), ("utf-8", "UTF-8")], advanced=True),
        field("unit", "桁の数え方", "select", "width", [("width", "全角は2桁、半角は1桁(Shift_JISのバイト数)"), ("chars", "全角も半角も1桁(文字数)")], advanced=True),
    )

    def run(self, job, files, opts):
        layouts = [f for f in files if f.suffix.lower() in LAYOUT]
        data = [f for f in files if f not in layouts]
        if not layouts:
            raise UserError("定義ファイルがありません。項目名と桁数を書いたCSVかExcelを、固定長ファイルと一緒に入れてください。ひな形は「使い方とヘルプ」にあります。")
        if len(layouts) > 1:
            raise UserError(f"CSVかExcelが{len(layouts)}件あり、どれが定義ファイルか決められません({'、'.join(f.name for f in layouts[:5])})。定義ファイルは1件だけにしてください。")
        if not data:
            raise UserError(f"固定長ファイルがありません。{' '.join(DATA)} のファイルを、定義ファイルと一緒に入れてください。")
        kinds, notes = read_layout(job, layouts[0]), []
        for i, f in enumerate(data):
            job.progress(i, len(data), f.name)
            try:
                tables = split(job, f, kinds, opts)
                if opts["to"] == "xlsx":
                    write_xlsx(job, f.stem + ".xlsx", [(t, h, [[to_number(str(v)) if isinstance(v, Num) else v for v in r] for r in rows]) for t, h, rows in tables])
            except UserError as e:
                job.warn(f"{e} 変換していません。")
                continue
            big = sorted(tables, key=lambda t: (t[0] == OTHER, -len(t[2])))      # 画面に冒頭を出すのは、いちばん件数の多い種別
            if job.preview is None:
                job.preview = preview(*big[0][1:])
            if opts["to"] == "csv":
                for t, h, rows in big:
                    name = f"{f.stem}_{t}.csv"
                    write_csv(job, name, h, rows, opts["encoding"], quote=opts["quote"])
                    warn_formula(job, name, rows)
            count = {t: len(rows) for t, _, rows in tables}
            notes.append(f"{f.name}: " + "、".join(f"{t}{count.get(t, 0):,}件" for t in [k.name for k in kinds] + [OTHER] * (OTHER in count)))
        if not notes:
            raise UserError("変換できるファイルがありませんでした。" + (job.warnings[-1] if job.warnings else ""))
        job.summary = "。".join(notes[:5]) + (f"。ほか{len(notes) - 5}ファイル" if len(notes) > 5 else "") + "。"
        job.progress(len(data), len(data))
