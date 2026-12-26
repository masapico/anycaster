"""文字コード・改行コードの変換。"""
import re

from ..core import Tool, UserError, field, register
from ..textio import ENCODINGS, LABEL, describe_lost, detect, encode_text

_XML = re.compile(r"""^(\s*<\?xml[^>]*encoding\s*=\s*["'])([^"']+)(["'])""")
_HTML = re.compile(r"""(<meta[^>]*charset\s*=\s*["']?)([\w\-]+)""", re.I)
_DECL = {"utf-8": "UTF-8", "utf-8-sig": "UTF-8", "cp932": "Shift_JIS", "euc_jp": "EUC-JP", "iso2022_jp": "ISO-2022-JP", "utf-16": "UTF-16"}


@register
class Encoding(Tool):
    id = "encoding"
    name = "文字コードの変換"
    short = "文字コード"
    group = "文字"
    summary = "テキスト、CSV、XMLなどの文字コードと改行をそろえます。元の文字コードは自動で判定します。"
    accept = (".txt", ".csv", ".tsv", ".xml", ".html", ".htm", ".json", ".log", ".md", ".ini", ".cfg", ".conf", ".sql", ".yaml", ".yml",
              ".css", ".js", ".py", ".java", ".c", ".h", ".cpp", ".cs", ".vb", ".bas", ".cls", ".vbs", ".bat", ".ps1", ".sh", ".dat", ".prn")
    fields = (
        field("to", "変換後の文字コード", "select", "utf-8", ENCODINGS),
        field("from", "元の文字コード", "select", "auto", [("auto", "自動で判定")] + [(v, LABEL[v]) for v, _ in ENCODINGS if v != "utf-8-sig"]),
        field("newline", "改行", "select", "keep", [("keep", "変えない"), ("crlf", "CRLF(Windows)"), ("lf", "LF(Linux、Mac)")]),
        field("missing", "変換先にない文字があったら", "select", "stop", [("stop", "そのファイルは変換しない"), ("geta", "〓に置き換える"), ("ref", "&#x…; の形で残す")],
              help="Shift_JISなどに変換するときだけ関係します。", when={"to": ["cp932", "euc_jp", "iso2022_jp"]}),
        field("declare", "XMLとHTMLの文字コード宣言も書き換える", "bool", True, advanced=True),
    )

    def run(self, job, files, opts):
        to, ok, kinds = opts["to"], 0, {}
        for i, f in enumerate(files):
            job.progress(i, len(files), f.name)
            data = f.read_bytes()
            src, sure = (opts["from"], True) if opts["from"] != "auto" else detect(data)
            if src is None:
                job.warn(f"{f.name}: 文字コードを判定できません。テキストではないか、途中で壊れています。変換していません。")
                continue
            try:
                text = data.decode("utf-8-sig" if src == "utf-8" else src)
            except UnicodeDecodeError as e:
                line = data[:e.start].count(b"\n") + 1
                job.warn(f"{f.name}: {LABEL[src]}として読めない部分が{line}行目にあります。変換していません。")
                continue
            if not sure:
                job.warn(f"{f.name}: {LABEL[src]}と判定しましたが、確実ではありません。中身を確かめてください。")
            if opts["newline"] != "keep":
                text = re.sub(r"\r\n|\r|\n", "\r\n" if opts["newline"] == "crlf" else "\n", text)
            if opts["declare"]:
                ext = f.suffix.lower()
                if ext == ".xml":
                    text = _XML.sub(lambda m: m[1] + _DECL[to] + m[3], text, count=1)
                elif ext in (".html", ".htm"):
                    text = _HTML.sub(lambda m: m[1] + _DECL[to], text, count=1)
            out, swapped, lost = encode_text(text, to, opts["missing"])
            if lost:
                what = describe_lost(lost)
                if opts["missing"] == "stop":
                    job.warn(f"{f.name}: {LABEL[to]}にない文字があるため、変換していません: {what}")
                    continue
                job.warn(f"{f.name}: {LABEL[to]}にない文字を置き換えました: {what}")
            if swapped:
                job.warn(f"{f.name}: 「～」「－」など、見た目が同じ別の文字に{swapped}か所置き換えました。")
            job.out(f.name).write_bytes(out)
            kinds[LABEL[src]] = kinds.get(LABEL[src], 0) + 1
            ok += 1
            if job.preview is None:
                job.preview = dict(kind="text", text=text[:600], more=len(text) > 600)
        if not ok:
            raise UserError("変換できたファイルがありませんでした。")
        job.summary = f"{len(files)}件中{ok}件を{LABEL[to]}に変換しました。元は " + "、".join(f"{k} {v}件" for k, v in kinds.items()) + " です。"
        job.progress(len(files), len(files))
