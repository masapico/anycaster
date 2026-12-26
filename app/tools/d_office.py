"""Word と PowerPoint の本文と表を取り出す。中身はXMLなので、ライブラリを足さずに読む。取り出さなかったものは必ず知らせる。"""
import posixpath
import re
import zipfile
from collections import Counter

from ..core import Tool, UserError, field, log_error, register
from ..textio import preview, warn_formula, write_csv, write_xlsx
from .e_xml_table import kids, parse, tag

SKIP = {"del", "moveFrom", "pPr", "rPr", "tblPr", "tblGrid", "trPr", "tcPr", "rt", "instrText", "delText", "delInstrText"}     # 変更履歴で消した文字、書式、ふりがな、式


def attr(e, name, default=None):
    """名前空間を問わずに属性を読む。"""
    return next((v for k, v in e.attrib.items() if k.rpartition("}")[2] == name), default)


def find(e, *path):
    for name in path:
        e = next((c for c in kids(e) if tag(c) == name), None) if e is not None else None
    return e


def on(e):
    """<w:vanish/> や <w:vanish w:val="0"/> のような、オンとオフの指定。"""
    return e is not None and attr(e, "val", "1") not in ("0", "false", "off")


def branch(e):
    """AlternateContent には同じ内容が新旧2通り入っている。片方だけを返す。"""
    e = next((x for name in ("Choice", "Fallback") if (x := find(e, name)) is not None), None)
    return kids(e) if e is not None else []


def has_text(root):
    return any(tag(e) == "t" and (e.text or "").strip() for e in root.iter() if isinstance(e.tag, str))


class Package:
    """zip の中の部品と、部品どうしのつながり(rels)。"""
    def __init__(self, z):
        self.z, self.names = z, set(z.namelist())

    def xml(self, part):
        return parse(self.z.read(part))[0]

    def rels(self, part):
        """{番号: (種類, 部品の場所)}"""
        folder, name = posixpath.split(part)
        path = posixpath.join(folder, "_rels", name + ".rels")
        out = {}
        for r in kids(self.xml(path)) if path in self.names else []:
            to = r.get("Target", "")
            to = to.lstrip("/") if to.startswith("/") else posixpath.normpath(posixpath.join(folder, to))
            if r.get("TargetMode") != "External" and to in self.names:
                out[r.get("Id")] = (r.get("Type", "").rpartition("/")[2], to)
        return out


class Reader:
    """items に、出てきた順の中身を入れる: ("slide", 番号) ("head", 段, 文) ("list", 段, 文) ("text", 文) ("table", 行の並び)"""
    def __init__(self, pkg, main, root):
        self.pkg, self.root, self.links = pkg, root, pkg.rels(main)
        self.items, self.seen = [], Counter()

    def kind(self, *names):
        return [to for t, to in self.links.values() if t in names]

    def graphic(self, e):
        """図の種類を数える。"""
        for x in e.iter():
            if isinstance(x.tag, str):
                if tag(x) in ("blip", "imagedata"):
                    self.seen["image"] += 1
                elif tag(x) == "graphicData" and re.search(r"chart|diagram", x.get("uri", "")):
                    self.seen["chart"] += 1


class Word(Reader):
    def read(self):
        self.styles = {attr(s, "styleId"): s for to in self.kind("styles") for s in kids(self.pkg.xml(to)) if tag(s) == "style"}
        self.normal = next((k for k, s in self.styles.items() if attr(s, "type") == "paragraph" and attr(s, "default") in ("1", "true")), None)
        self.numbers = {}
        for to in self.kind("numbering"):
            root = self.pkg.xml(to)
            forms = {attr(a, "abstractNumId"): {attr(l, "ilvl"): attr(f, "val") for l in kids(a) if tag(l) == "lvl" and (f := find(l, "numFmt")) is not None}
                     for a in kids(root) if tag(a) == "abstractNum"}
            self.numbers = {attr(n, "numId"): forms.get(attr(a, "val"), {}) for n in kids(root) if tag(n) == "num" and (a := find(n, "abstractNumId")) is not None}
        self.notes = []                         # (種類, 番号)。本文に出てきた順
        body = find(self.root, "body")
        self.items = self.blocks(body) if body is not None else []
        texts = {}
        for to in self.kind("footnotes", "endnotes"):
            root = self.pkg.xml(to)
            texts |= {(tag(n), attr(n, "id")): n for n in kids(root)}
        for i, key in enumerate(self.notes, 1):
            if key in texts:
                self.items.append(("text", f"[注{i}] " + self.flat(self.blocks(texts[key]))))
        self.seen["comment"] += sum(has_text(self.pkg.xml(to)) for to in self.kind("comments"))
        self.seen["header"] += sum(has_text(self.pkg.xml(to)) for to in self.kind("header", "footer"))

    def blocks(self, e):
        out = []
        for c in kids(e):
            t = tag(c)
            if t == "p":
                out += self.paragraph(c)
            elif t == "tbl":
                if g := self.table(c):
                    out.append(("table", g))
            elif t == "AlternateContent":
                for b in branch(c):
                    out += self.blocks(b)
            elif t not in SKIP and t not in ("sectPr", "sdtPr"):
                out += self.blocks(c)
        return out

    @staticmethod
    def flat(items):
        """表のセルや注の中身を、1つの文字列にする。"""
        return "\n".join("\n".join("\t".join(r) for r in i[1]) if i[0] == "table" else i[-1] for i in items)

    def paragraph(self, p):
        boxes, parts = [], []
        self.runs(p, parts, boxes)
        text = "".join(parts).strip("\n")
        out = []
        if text.strip():
            level, num = self.style(p)
            if num:
                form = self.numbers.get(num[0], {}).get(num[1], "bullet")
                self.seen["number"] += form not in ("bullet", "none")
            out.append(("head", level, text) if level else ("list", int(num[1]) if num[1].isdigit() else 0, text) if num else ("text", text))
        return out + boxes                      # テキストボックスは、置かれた段落のすぐ後に入れる

    def runs(self, e, parts, boxes):
        for c in kids(e):
            t = tag(c)
            if t == "t":
                parts.append(c.text or "")
            elif t == "tab":
                parts.append("\t")
            elif t in ("br", "cr"):
                parts.append("\n")
            elif t == "noBreakHyphen":
                parts.append("-")
            elif t == "sym":
                self.seen["symbol"] += 1
                parts.append("□")
            elif t in ("footnoteReference", "endnoteReference"):
                self.notes.append((t[:-9], attr(c, "id")))
                parts.append(f"[注{len(self.notes)}]")
            elif t == "txbxContent":
                boxes += self.blocks(c)
            elif t == "AlternateContent":
                for b in branch(c):
                    self.runs_one(b, parts, boxes)
            elif t not in SKIP:
                self.runs_one(c, parts, boxes)
            elif t == "rt":
                self.seen["ruby"] += 1

    def runs_one(self, e, parts, boxes):
        t = tag(e)
        if t in ("drawing", "pict", "object"):
            self.graphic(e)
        elif t == "r" and on(find(e, "rPr", "vanish")) and has_text(e):
            self.seen["vanish"] += 1
        self.runs(e, parts, boxes)

    def style(self, p):
        """(見出しの段 or 0, (番号の定義, 段) or None)。スタイルは継承元までたどる。日本語版はIDが数字なので、名前で見分ける。"""
        level = num = ilvl = None
        pr, sid, done = find(p, "pPr"), None, set()
        if pr is not None and (s := find(pr, "pStyle")) is not None:
            sid = attr(s, "val")
        sid = sid or self.normal
        while True:
            if pr is not None:
                if level is None and (o := find(pr, "outlineLvl")) is not None:
                    level = int(attr(o, "val", "9")) + 1
                if num is None and (n := find(pr, "numPr", "numId")) is not None:
                    num = attr(n, "val")
                if ilvl is None and (n := find(pr, "numPr", "ilvl")) is not None:
                    ilvl = attr(n, "val")
            s = self.styles.get(sid)
            if s is None or sid in done:
                break
            done.add(sid)
            name = (attr(n, "val", "") if (n := find(s, "name")) is not None else "").lower()
            if level is None and (m := re.fullmatch(r"heading (\d)|title", name)):
                level = int(m[1] or 1)
            pr = find(s, "pPr")
            sid = attr(b, "val") if (b := find(s, "basedOn")) is not None else None
        return level if level and level <= 9 else 0, (num, ilvl or "0") if num and num != "0" else None

    def inside(self, e, name):
        """行やセルは、内容コントロールなどに包まれていることがある。"""
        for c in kids(e):
            if tag(c) == name:
                yield c
            elif tag(c) not in SKIP and tag(c) != "sdtPr":
                yield from self.inside(c, name)

    def table(self, e):
        grid = []
        for tr in self.inside(e, "tr"):
            if find(tr, "trPr", "del") is not None:
                continue
            before = find(tr, "trPr", "gridBefore")
            row = [""] * (int(attr(before, "val", "0")) if before is not None else 0)
            for tc in self.inside(tr, "tc"):
                span, v = find(tc, "tcPr", "gridSpan"), find(tc, "tcPr", "vMerge")
                n = min(max(int(attr(span, "val", "1")), 1), 1000) if span is not None else 1
                text = self.flat(self.blocks(tc))
                if v is not None and attr(v, "val", "continue") == "continue" and grid and len(row) < len(grid[-1]):
                    text = grid[-1][len(row)]
                row += [text] * n
            grid.append(row)
        return square(grid)


class Slides(Reader):
    def read(self, notes):
        ids = find(self.root, "sldIdLst")
        for n, s in enumerate(kids(ids) if ids is not None else [], 1):
            link = next((v for k, v in s.attrib.items() if k.endswith("}id")), None)
            if link not in self.links:
                continue
            part = self.links[link][1]
            root, links = self.pkg.xml(part), self.pkg.rels(part)
            self.items.append(("slide", n))
            if attr(root, "show") in ("0", "false"):
                self.seen["hidden"] += 1
            self.shapes(find(root, "cSld", "spTree"))
            for kind, to in links.values():
                if kind == "comments":
                    self.seen["comment"] += 1
                elif kind == "notesSlide":
                    keep, self.items = self.items, []
                    before = self.seen.copy()
                    self.shapes(find(self.pkg.xml(to), "cSld", "spTree"), note=True)
                    self.items, got = keep, self.items
                    if got and notes:
                        self.items += [("head", 3, "ノート")] + got
                    else:
                        self.seen = before
                    if got and not notes:
                        self.seen["note"] += 1

    def shapes(self, tree, note=False):
        for e in kids(tree) if tree is not None else []:
            self.shape(e, note)

    def shape(self, e, note):
        t = tag(e)
        if t == "AlternateContent":
            for b in branch(e):
                self.shape(b, note)
        elif t == "grpSp":
            self.shapes(e, note)
        elif t == "pic":
            self.seen["image"] += not note
        elif t == "graphicFrame":
            tbl = find(e, "graphic", "graphicData", "tbl")
            if tbl is None:
                self.graphic(e)
            elif g := self.table(tbl):
                self.items.append(("table", g))
        elif t == "sp":
            ph = find(e, "nvSpPr", "nvPr", "ph")
            kind = attr(ph, "type", "body") if ph is not None else ""
            body = find(e, "txBody")
            if body is None or kind in ("sldNum", "dt") or note and kind != "body":
                return
            if kind in ("ftr", "hdr"):
                self.seen["header"] += has_text(body)
                return
            lines = [(p, x) for p in kids(body) if tag(p) == "p" and (x := self.line(p)).strip()]
            if kind in ("title", "ctrTitle"):
                if lines:
                    self.items.append(("head", 2, " ".join(x.replace("\n", " ") for _, x in lines)))
                return
            for p, x in lines:
                pr = find(p, "pPr")
                self.seen["number"] += pr is not None and find(pr, "buAutoNum") is not None
                level = int(attr(pr, "lvl", "0")) if pr is not None else 0
                self.items.append(("list", level, x) if kind == "body" and not note else ("text", x))

    def line(self, e):
        out = []
        for c in kids(e):
            t = tag(c)
            if t == "t":
                out.append(c.text or "")
            elif t == "br":
                out.append("\n")
            elif t == "AlternateContent":
                out += [self.line(b) for b in branch(c)]
            elif t not in SKIP and t != "endParaRPr":
                out.append(self.line(c))
        return "".join(out)

    def table(self, e):
        grid = []
        for tr in (c for c in kids(e) if tag(c) == "tr"):
            row = []
            for tc in (c for c in kids(tr) if tag(c) == "tc"):
                body = find(tc, "txBody")
                text = "\n".join(self.line(p) for p in kids(body) if tag(p) == "p") if body is not None else ""
                if attr(tc, "vMerge") in ("1", "true") and grid and len(row) < len(grid[-1]):
                    text = grid[-1][len(row)]
                elif attr(tc, "hMerge") in ("1", "true") and row:
                    text = row[-1]
                row.append(text)
            grid.append(row)
        return square(grid)


def square(grid):
    """行の長さをそろえる。文字が1つもない表(飾りの枠など)は捨てる。"""
    width = max(map(len, grid), default=0)
    return [r + [""] * (width - len(r)) for r in grid] if any(v.strip() for r in grid for v in r) else None


def load(f, notes):
    """読み終えた Reader を返す。"""
    with open(f, "rb") as r:
        if r.read(8) == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            raise UserError(f"{f.name}: パスワードなどで保護されているか、古い形式(.doc、.ppt)です。保護を外すか、新しい形式で保存し直してから出してください。")
    try:
        with zipfile.ZipFile(f) as z:
            if sum(i.file_size for i in z.infolist()) > 1 << 30:
                raise UserError(f"{f.name}: 中身が大きすぎます(展開後1GB超)。", "上限")
            pkg = Package(z)
            main = next(to for kind, to in pkg.rels("").values() if kind == "officeDocument")
            root = pkg.xml(main)
            if tag(root) == "document":
                got = Word(pkg, main, root)
                got.read()
            elif tag(root) == "presentation":
                got = Slides(pkg, main, root)
                got.read(notes)
            else:
                raise UserError(f"{f.name}: WordやPowerPointのファイルではありません。")
            return got
    except UserError:
        raise
    except Exception as e:
        log_error("office読み込み", e)
        raise UserError(f"{f.name}: WordやPowerPointとして開けません。壊れている可能性があります。")


def to_text(items):
    out = []
    for kind, *v in items:
        if kind == "slide":
            out.append(("\n" if out else "") + f"【スライド {v[0]}】")
        elif kind == "table":
            out += ["\t".join(re.sub(r"\s*[\t\n]\s*", " ", c) for c in r) for r in v[0]]
        else:
            out.append(v[-1])
    return "\n".join(out)


def to_md(items):
    out, before = [], None
    for kind, *v in items:
        if kind == "slide":
            s = f"# スライド {v[0]}"
        elif kind == "page":
            s = f"<!-- {v[0]}ページ -->"
        elif kind == "head":
            s = "#" * min(v[0], 6) + " " + v[1].replace("\n", " ")
        elif kind == "list":
            s = "  " * v[0] + "- " + v[1].replace("\n", " ")
        elif kind == "table":
            s = "\n".join("| " + " | ".join(c.replace("|", "\\|").replace("\n", "<br>") for c in r) + " |" + ("\n|" + " --- |" * len(r) if i == 0 else "")
                          for i, r in enumerate(v[0]))
        else:
            s = v[0].replace("\n", "  \n")
        out.append(("" if not out else "\n" if kind == before == "list" else "\n\n") + s)
        before = kind
    return "".join(out) + "\n"


NOTICE = [
    ("hidden", "非表示のスライド{n}枚も含めました。渡してよい内容か確かめてください。"),
    ("vanish", "隠し文字も{n}か所含めました。渡してよい内容か確かめてください。"),
    ("image", "画像が{n}個あります。画像の中の文字は取り出していません。必要なら、PDFにしてから「画像・PDFの文字読み取り」を使ってください。"),
    ("chart", "グラフやSmartArtが{n}個あります。その中の文字は取り出していません。"),
    ("number", "自動で付く段落番号が{n}か所あります。番号は取り出していません。"),
    ("symbol", "記号用の書体で入れた文字{n}か所を□にしました。"),
    ("ruby", "ふりがな{n}か所は取り出していません。"),
    ("header", "ヘッダーやフッターは取り出していません。"),
    ("comment", "コメントは取り出していません。"),
    ("note", "発表者ノートが{n}枚にあります。設定がオフなので取り出していません。"),
]


@register
class Office(Tool):
    id = "office"
    name = "Word・PowerPointの文字を取り出す"
    short = "Wordの文字"
    group = "読み取り"
    summary = "本文と表を、テキストやMarkdown、Excelで取り出します。変更履歴で消した文字は含めません。"
    accept = (".docx", ".docm", ".pptx", ".pptm")
    fields = (
        field("formats", "受け取る形式", "checks", ["txt"], [("txt", "テキスト"), ("md", "Markdown(見出しや表の形を記号で残したテキスト)"), ("xlsx", "表だけExcel"), ("csv", "表だけCSV")], topic="markdown"),
        field("notes", "PowerPointの発表者ノートも含める", "bool", True),
    )

    def run(self, job, files, opts):
        fmts = opts["formats"]
        if not fmts:
            raise UserError("受け取る形式を1つ以上選んでください。", "入力", "formats")
        done = chars = tables = 0
        for i, f in enumerate(files):
            job.progress(i, len(files), f.name)
            try:
                got = load(f, opts["notes"])
            except UserError as e:
                job.skip(e)
                continue
            for key, text in NOTICE:
                if n := got.seen[key]:
                    job.warn(f"{f.name}: " + text.format(n=n))
            if all(k == "slide" for k, *_ in got.items):
                job.skip(f"{f.name}: 取り出せる文字がありませんでした。")
                continue
            done += 1
            text, grids = to_text(got.items), [v[0] for k, *v in got.items if k == "table"]
            chars += len(text)
            tables += len(grids)
            if "txt" in fmts:
                job.out(f.stem + ".txt").write_bytes(text.replace("\n", "\r\n").encode("utf-8-sig", "replace"))
            if "md" in fmts:
                job.out(f.stem + ".md").write_bytes(to_md(got.items).encode("utf-8", "replace"))
            if {"xlsx", "csv"} & set(fmts) and not grids:
                job.warn(f"{f.name}: 表がないため、表のファイルはありません。")
            if "xlsx" in fmts and grids:
                write_xlsx(job, f.stem + ".xlsx", [(f"表{k}", None, g) for k, g in enumerate(grids, 1)])
            if "csv" in fmts:
                for k, g in enumerate(grids, 1):
                    name = f"{f.stem}_表{k}.csv"
                    write_csv(job, name, None, g)
                    warn_formula(job, name, g)
            if job.preview is None:
                if {"txt", "md"} & set(fmts):
                    job.preview = dict(kind="text", text=text[:1200], more=len(text) > 1200)
                elif grids:
                    job.preview = preview(None, grids[0])
        if not done:
            raise UserError("文字を取り出せるファイルがありませんでした。" + (job.warnings[0] if job.warnings else ""))
        job.summary = f"{len(files)}件中{done}件から、{chars:,}文字と表{tables}個を取り出しました。"
        job.progress(len(files), len(files))
