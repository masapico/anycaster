"""全角と半角、空白、日付の書き方をそろえる。意味が変わりうるものは推測せず、残して知らせる。"""
import datetime as dt
import re
import unicodedata
from collections import Counter

from ..core import Tool, UserError, field, register
from ..textio import ENCODINGS, LABEL, describe_lost, detect, encode_text, preview, read_csv, write_csv

D = dt.date
ERAS = [("令和", "R", D(2019, 5, 1), D.max), ("平成", "H", D(1989, 1, 8), D(2019, 4, 30)), ("昭和", "S", D(1926, 12, 25), D(1989, 1, 7)),
        ("大正", "T", D(1912, 7, 30), D(1926, 12, 25)), ("明治", "M", D(1868, 1, 25), D(1912, 7, 30))]
SOLAR = D(1873, 1, 1)           # これより前は旧暦で、西暦と月日が一致しない

_ALNUM = {c: c - 0xFEE0 for r in ("０９", "ＡＺ", "ａｚ") for c in range(ord(r[0]), ord(r[1]) + 1)}
_SIGNS = {c: c - 0xFEE0 for c in range(0xFF01, 0xFF5E)}      # 「～」は波線として使うので変えない
_DIGITS = {c: c - 0xFEE0 for c in range(ord("０"), ord("９") + 1)} | {ord("／"): "/", ord("．"): ".", ord("－"): "-", ord("："): ":"}
_KANA = re.compile(r"[\uff61-\uff9f]+")
_SPACES = re.compile(r"[ \t\u3000\u00a0]{2,}")

_KANJI = r"(?P<era>明治|大正|昭和|平成|令和)\s*(?P<ey>元|\d{1,2})(?:年\s*(?P<m1>\d{1,2})月\s*(?P<d1>\d{1,2})日|(?P<s1>[./-])(?P<m2>\d{1,2})(?P=s1)(?P<d2>\d{1,2}))"
_AD = r"(?P<y>\d{4})(?:年\s*(?P<m3>\d{1,2})月\s*(?P<d3>\d{1,2})日|(?P<s2>[./-])(?P<m4>\d{1,2})(?P=s2)(?P<d4>\d{1,2}))"
# S1-2-3 は品番や番地と区別できないので、記号の元号は「.」「/」「年月日」のときだけ日付とみなす
_LETTER = r"(?P<letter>[MTSHR])(?P<ly>\d{1,2})(?:年\s*(?P<m5>\d{1,2})月\s*(?P<d5>\d{1,2})日|(?P<s3>[./])(?P<m6>\d{1,2})(?P=s3)(?P<d6>\d{1,2}))"
_CELL = re.compile(rf"(?:{_KANJI}|{_AD}|{_LETTER})(?P<time>\s+\d{{1,2}}:\d{{2}}(?::\d{{2}})?)?")
_TEXT = re.compile(rf"(?<![\d./-])(?:{_KANJI}|{_AD})(?![\d./-]?\d)")
_VAGUE = re.compile(r"\d{1,2}/\d{1,2}/(?:\d{2}|\d{4})|\d{2}/\d{1,2}/\d{1,2}")


def kana(s):
    s = unicodedata.normalize("NFKC", s)
    return s.replace("\u3099", "゛").replace("\u309a", "゜")


def date(m, style):
    """(書き直した日付 or None, 変えなかった理由 or None)"""
    g = lambda *ks: next((m.groupdict().get(k) for k in ks if m.groupdict().get(k)), None)
    month, day = int(g("m1", "m2", "m3", "m4", "m5", "m6")), int(g("d1", "d2", "d3", "d4", "d5", "d6"))
    era = next((e for e in ERAS if e[0] == g("era") or e[1] == g("letter")), None)
    if era:
        n = 1 if g("ey") == "元" else int(g("ey", "ly"))
        year = era[2].year + n - 1
        if era[0] == "明治" and 1 <= n <= 5:
            return None, "旧暦の日付"
    else:
        n, year = None, int(g("y"))
    try:
        day_ = D(year, month, day)
    except ValueError:
        return None, "存在しない日付"
    if era and (n < 1 or not era[2] <= day_ <= era[3]):
        return None, "元号の期間に合わない日付"
    if style == "iso":
        return day_.isoformat(), None
    if style == "slash":
        return f"{day_.year:04}/{day_.month:02}/{day_.day:02}", None
    if day_ < SOLAR:
        return None, "旧暦の日付"
    e = next(e for e in ERAS if day_ >= e[2])
    n = day_.year - e[2].year + 1
    return f"{e[0]}{'元' if n == 1 else n}年{day_.month}月{day_.day}日", None


class Fixer:
    def __init__(self, opts):
        self.o = opts
        self.hit, self.left = Counter(), {}

    def skip(self, why, where):
        self.left.setdefault(why, []).append(where)

    def step(self, kind, old, new):
        if new != old:
            self.hit[kind] += 1
        return new

    def fix(self, s, where, cell):
        if self.o["width"] != "keep":
            s = self.step("英数字", s, s.translate(_ALNUM if self.o["width"] == "alnum" else _SIGNS))
        if self.o["kana"]:
            s = self.step("カナ", s, _KANA.sub(lambda m: kana(m[0]), s))
        if self.o["space"]:
            s = self.step("空白", s, _SPACES.sub(lambda m: m[0][0], s.strip(" \t\r\n\u3000\u00a0")) if cell else s.rstrip(" \t\u3000\u00a0"))
        if self.o["date"] == "keep":
            return s
        plain = s.translate(_DIGITS)
        if cell:
            t = plain.strip()
            if m := _CELL.fullmatch(t):
                new, why = date(m, self.o["date"])
                if new:
                    return self.step("日付", s, new + (m["time"] or ""))
                self.skip(why, where)
            elif _VAGUE.fullmatch(t):
                self.skip("年、月、日の順が決められない日付", where)
            return s
        out, at = [], 0
        for m in _TEXT.finditer(plain):         # 1文字は1文字に置き換えているので、位置は元の文と同じ
            new, why = date(m, self.o["date"])
            if new:
                out += [s[at:m.start()], self.step("日付", s[m.start():m.end()], new)]
                at = m.end()
            else:
                self.skip(why, where)
        return "".join(out) + s[at:]


@register
class Normalize(Tool):
    id = "normalize"
    name = "文字と日付の書き方をそろえる"
    short = "表記をそろえる"
    group = "文字"
    summary = "全角と半角、余分な空白、和暦と西暦などの書き方をそろえます。①や㈱などの記号は変えません。"
    accept = (".csv", ".tsv", ".txt")
    fields = (
        field("width", "全角の英数字", "select", "alnum", [("alnum", "英字と数字を半角にする"), ("all", "記号も半角にする"), ("keep", "変えない")]),
        field("date", "日付", "select", "keep", [("keep", "変えない"), ("iso", "2026-12-26"), ("slash", "2026/12/26"), ("wareki", "令和8年12月26日")],
              help="「01/02/03」のように順が決められないものは、変えずに知らせます。"),
        field("columns", "そろえる列の見出し", "text", "", help="CSVとTSVだけに使います。例: 氏名,登録日。空欄なら全部の列です。"),
        field("kana", "半角カナを全角にする", "bool", True),
        field("space", "前後の空白と、続いた空白を取り除く", "bool", True, help="テキスト(.txt)では行の終わりの空白だけを取り、字下げは残します。"),
        field("dup", "まったく同じ行を1つにする", "bool", False, help="そろえたあとの内容で比べ、最初の1行を残します。"),
        field("header", "最初の行は見出しなので変えない", "bool", True, advanced=True, help="CSVとTSVだけに使います。"),
        field("encoding", "文字コード", "select", "keep", [("keep", "変えない")] + ENCODINGS, advanced=True),
    )

    def run(self, job, files, opts):
        total, removed, done = Counter(), 0, 0
        want = [c.strip() for c in re.split(r"[,、，]", opts["columns"]) if c.strip()]
        if want and not opts["header"]:
            raise UserError("列を見出しで選ぶときは、「最初の行は見出しなので変えない」をオンにしてください。")
        for i, f in enumerate(files):
            job.progress(i, len(files), f.name)
            fx = Fixer(opts)
            try:
                removed += (self.text if f.suffix.lower() == ".txt" else self.table)(job, f, opts, fx, want)
            except UserError as e:
                job.warn(f"{e} 変換していません。")
                continue
            done += 1
            total += fx.hit
            for why, at in fx.left.items():
                job.warn(f"{f.name}: {why}が{len(at)}か所あり、変えていません({'、'.join(at[:3])}{' ほか' if len(at) > 3 else ''})。")
        if not done:
            raise UserError("変換できたファイルがありませんでした。" + (job.warnings[0] if job.warnings else ""))
        what = [f"{k}{n:,}か所" for k, n in total.items()] + ([f"同じ行{removed:,}行の削除"] if removed else [])
        job.summary = f"{len(files)}件中{done}件を処理しました。" + (f"そろえたもの: {'、'.join(what)}。" if what else "変えるところはありませんでした。")
        job.progress(len(files), len(files))

    @staticmethod
    def codec(job, f, src, sure, opts):
        if not sure:
            job.warn(f"{f.name}: {LABEL[src]}と判定しましたが、確実ではありません。中身を確かめてください。")
        return {"ascii": "utf-8"}.get(src, src) if opts["encoding"] == "keep" else opts["encoding"]

    def table(self, job, f, opts, fx, want):
        rows, src, sure, delimiter, newline = read_csv(f)
        if not rows:
            raise UserError(f"{f.name}: 中身が空です。")
        head = rows.pop(0) if opts["header"] else None
        cols = None
        if want:
            names = [h.strip() for h in head]
            if lack := [c for c in want if c not in names]:
                raise UserError(f"{f.name}: 「{'」「'.join(lack)}」という列がありません。あるのは {'、'.join(names[:12])} です。")
            cols = {k for k, h in enumerate(names) if h in want}
        first = 2 if head else 1
        out = []
        for n, r in enumerate(rows):
            if n % 2000 == 0:
                job.progress(job.done, job.total, f"{f.name} {n:,}/{len(rows):,}行")
            out.append([fx.fix(v, f"{n + first}行目の{k + 1}列目", True) if cols is None or k in cols else v for k, v in enumerate(r)])
        cut = 0
        if opts["dup"]:
            kept = list(dict.fromkeys(map(tuple, out)))
            cut, out = len(out) - len(kept), kept
        if job.preview is None:
            job.preview = preview(head, out)
        write_csv(job, f.name, head, out, self.codec(job, f, src, sure, opts), delimiter, newline)
        return cut

    def text(self, job, f, opts, fx, want):
        data = f.read_bytes()
        src, sure = detect(data)
        if src is None:
            raise UserError(f"{f.name}: 文字コードを判定できません。テキストではないか、途中で壊れています。")
        text = data.decode("utf-8-sig" if src == "utf-8" else src).lstrip("\ufeff")
        newline = "\r\n" if "\r\n" in text else "\n"
        lines = [fx.fix(s, f"{n}行目", False) for n, s in enumerate(re.split(r"\r\n|\r|\n", text), 1)]
        cut = 0
        if opts["dup"]:
            seen, kept = set(), []
            for s in lines:
                if s and s in seen:             # 段落の区切りの空行は残す
                    cut += 1
                    continue
                seen.add(s)
                kept.append(s)
            lines = kept
        if job.preview is None:
            body = "\n".join(lines)
            job.preview = dict(kind="text", text=body[:600], more=len(body) > 600)
        codec = self.codec(job, f, src, sure, opts)
        out, swapped, lost = encode_text(newline.join(lines), codec)
        if swapped:
            job.warn(f"{f.name}: 「～」「－」など、見た目が同じ別の文字に{swapped}か所置き換えました。")
        if lost:
            job.warn(f"{f.name}: {LABEL[codec]}にない文字を〓に置き換えました: {describe_lost(lost)}")
        job.out(f.name).write_bytes(out)
        return cut
