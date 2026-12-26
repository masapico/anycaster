"""たくさんのXMLを1つの表にまとめる。"""
import re
from collections import Counter

from lxml import etree

from ..core import Tool, UserError, field, register
from ..textio import ENCODINGS, NOTES, detect, preview, warn_formula, write_csv, write_xlsx

_DECL = re.compile(r"^\s*<\?xml[^>]*\?>")
_ENC = re.compile(rb"""^\s*<\?xml[^>]*encoding\s*=\s*["']([A-Za-z0-9._\-]+)["']""")
_ALIAS = {"shift_jis": "cp932", "shift-jis": "cp932", "sjis": "cp932", "x-sjis": "cp932", "windows-31j": "cp932", "ms932": "cp932"}


def parse(data):
    """(ルート要素, 注意 or None)。Shift_JIS宣言でも ①㈱髙 等を読めるよう、先にPython側で復号する。"""
    note, declared = None, None
    m = _ENC.match(data)
    if m:
        declared = _ALIAS.get(m[1].decode().lower(), m[1].decode().lower())
    codec = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig" if data[:3] == b"\xef\xbb\xbf" else declared or "utf-8-sig"
    try:
        text = data.decode(codec)
    except (UnicodeDecodeError, LookupError):
        found, _ = detect(data)
        if not found:
            raise ValueError("文字コードを判定できません")
        text, note = data.decode(found), f"宣言({codec})と実際の文字コード({found})が違うため、実際のほうで読みました"
    text = _DECL.sub("", text.lstrip("\ufeff"), count=1)
    p = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False, remove_comments=True, remove_pis=True)
    root = etree.fromstring(text.encode("utf-8", "surrogatepass"), p)
    if any(isinstance(e, etree._Entity) for e in root.iter()):
        note = "独自の実体参照(&名前;)は安全のため展開していません"
    return root, note


def tag(e):
    return etree.QName(e).localname


def kids(e):
    return [c for c in e if isinstance(c.tag, str)]


def own_text(e):
    return "".join([e.text or ""] + [(c.tail or "") for c in e]).strip()


def complex_(e):
    return bool(kids(e)) or bool(e.attrib)


def struct(e):
    p = []
    while e.getparent() is not None:
        p.append(tag(e))
        e = e.getparent()
    return "/".join(reversed(p))


@register
class XmlTable(Tool):
    id = "xml"
    name = "XMLを表データにまとめる"
    short = "XMLを表データに"
    group = "表とデータ"
    summary = "たくさんのXMLを読み、1つのExcelかCSVに整理します。くり返しの明細は1件ずつの行になります。"
    accept = (".xml",)
    fields = (
        field("format", "受け取る形式", "select", "xlsx", [("xlsx", "Excel"), ("csv", "CSV"), ("both", "両方")], topic="data"),
        field("record", "1行にする要素の名前", "text", "", help="空欄なら自動で決めます。例: 明細。「*」と入れると1ファイルを1行にします。"),
        field("parents", "親の項目(伝票番号など)を各行につける", "bool", True),
        field("repeat", "行の中でくり返す項目", "select", "columns", [("columns", "列を分ける(電話[1]、電話[2])"), ("join", "1つのセルにまとめる")], advanced=True),
        field("source", "元のファイル名の列をつける", "bool", True, advanced=True),
        field("numbers", "数字を数値にする(Excelのみ)", "bool", False, help="オフなら見たままの文字で入れます。オンでも先頭が0の番号は文字のままです。", when={"format": ["xlsx", "both"]}),
        field("encoding", "CSVの文字コード", "select", "utf-8-sig", ENCODINGS[:3], when={"format": ["csv", "both"]}, notes=NOTES, topic="encoding"),
    )

    def run(self, job, files, opts):
        docs, bad = [], []
        for i, f in enumerate(files):
            if i % 20 == 0:
                job.progress(i, len(files) * 2, f"{f.name} を読み込み中")
            try:
                root, note = parse(f.read_bytes())
                docs.append((f.name, root))
                if note:
                    job.warn(f"{f.name}: {note}。")
            except etree.XMLSyntaxError as e:
                bad.append((f.name, f"XMLとして正しくありません({e.lineno}行目付近)"))
            except ValueError as e:
                bad.append((f.name, str(e)))
        for n, why in bad:
            job.skip(f"{n}: {why}。このファイルは表に入っていません。")
        if not docs:
            raise UserError("読めるXMLがありませんでした。" + (f"{bad[0][0]}: {bad[0][1]}" if bad else ""))
        roots = Counter(tag(r) for _, r in docs)
        if len(roots) > 1:
            job.warn("種類の違うXMLが混ざっています(" + "、".join(f"{k} {v}件" for k, v in roots.most_common(5)) + ")。種類ごとに分けて出すと整った表になります。")

        # 1行にする要素を決める
        cand = Counter()
        for _, root in docs:
            for e in root.iter(etree.Element):
                cnt = Counter(c.tag for c in kids(e))
                for c in kids(e):
                    if cnt[c.tag] > 1 and complex_(c):
                        cand[struct(c)] += 1
        want, how = opts["record"].strip(), "指定"
        if want == "*":
            chosen = None
        elif want:
            chosen = {struct(e) for _, r in docs for e in r.iter(etree.Element)
                      if e.getparent() is not None and (tag(e) == want or struct(e) == want)}
            if not chosen:
                names = Counter(tag(e) for _, r in docs[:50] for e in r.iter(etree.Element) if complex_(e))
                raise UserError(f"「{want}」という要素がありません。使われている要素の例: " + "、".join(n for n, _ in names.most_common(12)), "入力", "record")
        else:
            how = "自動"
            chosen = {min(cand, key=lambda p: (p.count("/"), -cand[p]))} if cand else None

        picked = []         # (ファイル名, 行にする要素)
        for name, root in docs:
            hit = [root] if chosen is None else [e for e in root.iter(etree.Element) if e.getparent() is not None and struct(e) in chosen]
            if not hit:
                job.skip(f"{name}: 行にする要素「{' / '.join(sorted(chosen))}」がありません。このファイルは表に入っていません。")
            picked += [(name, e) for e in hit]

        # くり返す項目を先に洗い出し、1回だけの行と複数回の行で列名がずれないようにする
        rep = set()
        def scan(e, path):
            cnt = Counter(tag(c) for c in kids(e))
            for c in kids(e):
                p = f"{path}/{tag(c)}" if path else tag(c)
                if cnt[tag(c)] > 1:
                    rep.add(p)
                scan(c, p)
        for _, e in picked:
            scan(e, struct(e))
        join, dropped = opts["repeat"] == "join", Counter()

        def put(row, key, val):
            row[key] = f"{row[key]}\n{val}" if key in row else val

        def flat(e, path, shown, row, parent=False):
            for a, v in e.attrib.items():
                put(row, f"{shown or tag(e)}@{etree.QName(a).localname}", v)
            ch, tx = kids(e), own_text(e)
            if tx or not (ch or e.attrib):
                put(row, shown or tag(e), tx)
            seen, cnt = Counter(), Counter(tag(c) for c in ch)
            for c in ch:
                t = tag(c)
                p = f"{path}/{t}" if path else t
                if parent and cnt[t] > 1 and complex_(c):
                    dropped[p] += 1
                    continue
                seen[t] += 1
                s = f"{shown}/{t}" if shown else t
                if not join and (p in rep or cnt[t] > 1):
                    s += f"[{seen[t]}]"
                flat(c, p, s, row, parent)

        cols, rows = {}, []
        for i, (name, e) in enumerate(picked):
            if i % 500 == 0:
                job.progress(len(files) + int(len(files) * i / max(len(picked), 1)), len(files) * 2, "表に整理中")
            row = {}
            if opts["parents"]:
                chain, child = [], e
                while (par := child.getparent()) is not None:
                    chain.append((par, child))
                    child = par
                for par, child in reversed(chain):
                    base = struct(par)
                    for a, v in par.attrib.items():
                        put(row, f"{base or tag(par)}@{etree.QName(a).localname}", v)
                    cnt = Counter(tag(c) for c in kids(par))
                    for c in kids(par):
                        t = tag(c)
                        if t == tag(child):
                            continue
                        p = f"{base}/{t}" if base else t
                        if cnt[t] > 1 and complex_(c):
                            dropped[p] += 1
                        else:
                            flat(c, p, p, row, True)
            sp = struct(e)
            flat(e, sp, sp, row)
            rows.append((name, row))
            for k in row:
                cols.setdefault(k, len(cols))
        if dropped:
            job.warn("各行に入れなかった、別のくり返し項目があります: " + "、".join(dropped) + "。必要なら、その名前を「1行にする要素の名前」に入れてもう一度出してください。")

        # 新しい列は、最初に現れた行の並びに合わせて差し込む
        order = []
        for _, row in rows:
            pos = 0
            if all(k in cols and cols[k] is None for k in row):
                continue
            for k in row:
                if cols[k] is None:
                    pos = order.index(k) + 1
                else:
                    order.insert(pos, k)
                    cols[k] = None
                    pos += 1
        leaf = lambda k: k.rsplit("/", 1)[-1]
        dup = Counter(leaf(k) for k in order)
        src = ["元ファイル"] if opts["source"] else []
        header = src + [leaf(k) if dup[leaf(k)] == 1 and leaf(k) else k for k in order]
        table = [([n] if src else []) + [r.get(k, "") for k in order] for n, r in rows]
        if opts["format"] in ("xlsx", "both"):
            sheets = [("一覧", header, table)]
            if bad:
                sheets.append(("読めなかったファイル", ["ファイル", "理由"], [list(b) for b in bad]))
            write_xlsx(job, "XML一覧.xlsx", sheets, opts["numbers"])
        if opts["format"] in ("csv", "both"):
            write_csv(job, "XML一覧.csv", header, table, opts["encoding"])
            warn_formula(job, "XML一覧.csv", table)
        unit = "1ファイル" if chosen is None else "「" + " / ".join(sorted(chosen)) + "」1件"
        other = [p for p, _ in cand.most_common(6) if not chosen or p not in chosen]
        job.summary = f"{len(docs):,}ファイルを{len(table):,}行{len(header)}列にまとめました。{unit}が1行です({how})。" + (f"ほかに選べる要素: {'、'.join(leaf(o) for o in other)}" if other else "")
        job.preview = preview(header, table)
