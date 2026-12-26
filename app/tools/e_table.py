"""CSV、JSON、Excelの相互変換。番号や桁を壊さないことを優先する。"""
import json
import re

from ..core import Tool, UserError, field, register
from ..textio import _NUM, ENCODINGS, LABEL, NOTES, QUOTES, detect, preview, read_csv, to_number, warn_formula, write_csv, write_xlsx
from .b_excel_csv import extract, load


class Raw(str):
    """JSONに書かれていた数字。floatにすると桁が落ちるので、書かれていたまま持つ。"""


def _bad(name):
    raise ValueError(name)


def read_json(text):
    return json.loads(text, parse_int=Raw, parse_float=Raw, parse_constant=_bad)


def dumps(v):
    if isinstance(v, Raw):
        return str(v)
    if isinstance(v, dict):
        return "{" + ", ".join(f"{json.dumps(k, ensure_ascii=False)}: {dumps(x)}" for k, x in v.items()) + "}"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(map(dumps, v)) + "]"
    return json.dumps(v, ensure_ascii=False)


def records(name, data, lines, job):
    """JSONの中身を、1件ずつの並びにする。"""
    if lines:
        return data
    if isinstance(data, dict):
        many = [k for k, v in data.items() if isinstance(v, list) and v and all(isinstance(x, dict) for x in v)]
        if len(many) != 1:
            return [data]
        rest = [k for k in data if k != many[0]]
        if rest:
            job.warn(f"{name}: 「{many[0]}」の中身を表にしました。外側にある項目は入れていません: {'、'.join(rest[:8])}{' ほか' if len(rest) > 8 else ''}")
        return data[many[0]]
    return data if isinstance(data, list) else [data]


def flatten(v):
    """入れ子を「住所.市」のような列に開く。配列は1つのセルにJSONのまま入れる。"""
    row = {}

    def walk(v, path):
        if isinstance(v, dict) and (v or not path):
            for k, x in v.items():
                walk(x, f"{path}.{k}" if path else k)
            return
        key, n = path, 2
        while key in row:                       # {"a.b": 1, "a": {"b": 2}} のような重なり
            key, n = f"{path}_{n}", n + 1
        row[key] = dumps(v) if isinstance(v, (dict, list)) else v
    walk(v if isinstance(v, dict) else {"値": v}, "")
    return row


def names(header, width):
    """空や重複のない項目名にする。"""
    out, used = [], set()
    for i in range(width):
        base = str(header[i]).strip() if header and i < len(header) else ""
        base = base or f"列{i + 1}"
        name, n = base, 2
        while name in used:
            name, n = f"{base}_{n}", n + 1
        used.add(name)
        out.append(name)
    return out


def cell(v):
    return "" if v is None else ("true" if v else "false") if isinstance(v, bool) else str(v)


@register
class Table(Tool):
    id = "table"
    name = "表データの形式を変える"
    short = "表の形式"
    group = "表とデータ"
    summary = "CSV、JSON、Excelを互いに変換します。先頭の0や長い番号は、そのまま残します。"
    accept = (".csv", ".tsv", ".json", ".jsonl", ".ndjson", ".xlsx", ".xlsm", ".xls")
    trial = {"to": ["csv", "tsv"]}
    fields = (
        field("to", "変換後の形式", "select", "xlsx", [("xlsx", "Excel"), ("csv", "CSV"), ("tsv", "TSV(タブ区切り)"), ("json", "JSON"), ("jsonl", "JSON Lines(1行に1件)")], topic="data"),
        field("encoding", "文字コード", "select", "utf-8-sig", ENCODINGS[:3], when={"to": ["csv", "tsv"]}, notes=NOTES, topic="encoding"),
        field("quote", "値を「\"」で囲む", "select", "minimal", QUOTES, when={"to": ["csv", "tsv"]}),
        field("merge", "複数のファイルを、1つのExcelのシートにまとめる", "bool", False, when={"to": ["xlsx"]}),
        field("numbers", "数字を数値にする", "bool", False, when={"to": ["xlsx", "json", "jsonl"]},
              help="オフなら見たままの文字で入れます。オンでも、先頭が0の番号と16桁以上の番号は文字のままです。"),
        field("header", "最初の行を見出しとして使う", "bool", True, advanced=True, help="Excelの見出しは自動で探します。オフにすると見出しなしとして扱います。"),
    )

    def read(self, job, f, opts):
        """[(シート名, 見出し, 行, 元のJSON or None)]"""
        ext = f.suffix.lower()
        if ext in (".csv", ".tsv"):
            rows, codec, sure, _, _ = read_csv(f)
            if not sure:
                job.warn(f"{f.name}: {LABEL[codec]}と判定しましたが、確実ではありません。中身を確かめてください。")
            if not rows:
                raise UserError(f"{f.name}: 中身が空です。")
            head = rows.pop(0) if opts["header"] else None
            odd = sum(len(r) != len(head) for r in rows) if head else 0
            if odd:
                job.warn(f"{f.name}: 見出しと列の数が違う行が{odd}行あります。区切りがずれていないか確かめてください。")
            return [(f.stem, head, rows, None)]
        if ext in (".xlsx", ".xlsm", ".xls"):
            o = dict(fill=True, blank=True, trim=False, narrow=False, hidden=True)
            manual = None if opts["header"] else re.match(r"(\d)(\d)?", "0")
            return [(s[0], *got, None) for s in load(f) if (got := extract(job, f, s, o, manual))]
        data = f.read_bytes()
        codec, _ = detect(data)
        if codec is None:
            raise UserError(f"{f.name}: 文字コードを判定できません。")
        text, lines = data.decode("utf-8-sig" if codec == "utf-8" else codec).lstrip("\ufeff"), ext != ".json"
        try:
            if not lines:
                try:
                    got = read_json(text)
                except json.JSONDecodeError as e:
                    if e.msg != "Extra data":
                        raise UserError(f"{f.name}: JSONとして正しくありません({e.lineno}行目付近)。")
                    lines = True                # 拡張子は .json でも、中身が JSON Lines
            if lines:
                got = []
                for n, line in enumerate(text.split("\n"), 1):
                    if line.strip():
                        try:
                            got.append(read_json(line))
                        except json.JSONDecodeError:
                            raise UserError(f"{f.name}: {n}行目がJSONとして正しくありません。")
            recs = records(f.name, got, lines, job)
            if recs and all(isinstance(r, list) for r in recs):      # 行の配列
                rows = [[dumps(v) if isinstance(v, (dict, list)) else v for v in r] for r in recs]
                head = [cell(v) for v in rows.pop(0)] if opts["header"] else None
                return [(f.stem, head, rows, None)]
            flat = [flatten(r) for r in recs]
        except UserError:
            raise
        except ValueError:
            raise UserError(f"{f.name}: NaN など、JSONで使えない値があります。")
        except RecursionError:
            raise UserError(f"{f.name}: 入れ子が深すぎます。")
        if not flat:
            raise UserError(f"{f.name}: データが1件もありません。")
        cols = list(dict.fromkeys(k for r in flat for k in r))
        return [(f.stem, cols, [[r.get(k) for k in cols] for r in flat], recs)]

    def run(self, job, files, opts):
        to, sheets, count, done = opts["to"], [], 0, 0

        def excel(v):                           # JSONの数字は、元から数値なので数値で入れる
            return to_number(str(v)) if isinstance(v, Raw) or opts["numbers"] and isinstance(v, str) else v
        for i, f in enumerate(files):
            job.progress(i, len(files), f.name)
            try:
                tables = self.read(job, f, opts)
            except UserError as e:
                job.warn(f"{e} 変換していません。")
                continue
            if not tables:
                job.warn(f"{f.name}: 表がありません。")
                continue
            done += 1
            book = []
            for title, head, rows, recs in tables:
                count += len(rows)
                stem = f.stem if len(tables) == 1 else f"{f.stem}_{title}"
                if job.preview is None:
                    job.preview = preview(head, [[cell(v) for v in r] for r in rows[:9]])
                    job.preview["more_rows"] = max(len(rows) - 8, 0)
                if to == "xlsx":
                    book.append((title if len(tables) > 1 else f.stem, head, [[excel(v) for v in r] for r in rows]))
                elif to in ("csv", "tsv"):
                    out = [[cell(v) for v in r] for r in rows]
                    write_csv(job, f"{stem}.{to}", head, out, opts["encoding"], "\t" if to == "tsv" else ",", quote=opts["quote"])
                    warn_formula(job, f"{stem}.{to}", out)
                else:
                    if recs is None:
                        keys = names(head, max([len(head or [])] + [len(r) for r in rows]))
                        num = lambda v: Raw(v) if opts["numbers"] and type(v) is str and _NUM.fullmatch(v) and sum(c.isdigit() for c in v) <= 15 else v
                        recs = [dict(zip(keys, [num(v) for v in r] + [""] * (len(keys) - len(r)))) for r in rows]
                    body = [dumps(r) for r in recs]
                    text = "\n".join(body) + "\n" if to == "jsonl" else "[\n" + ",\n".join(body) + "\n]\n"
                    job.out(f"{stem}.{to}").write_bytes(text.encode("utf-8", "replace"))
            if to == "xlsx":
                if opts["merge"]:
                    sheets += [(t if len(tables) == 1 else f"{f.stem}_{t}", h, r) for t, h, r in book]
                else:
                    write_xlsx(job, f.stem + ".xlsx", book)
        if not done:
            raise UserError("変換できるファイルがありませんでした。" + (job.warnings[0] if job.warnings else ""))
        if sheets:
            write_xlsx(job, "まとめ.xlsx", sheets)
        job.summary = f"{len(files)}件中{done}件、合わせて{count:,}行を変換しました。"
        job.progress(len(files), len(files))
