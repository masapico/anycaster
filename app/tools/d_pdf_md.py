"""文字の情報があるPDFを、見出し・段落・箇条書き・表つきのMarkdownにする。

PDFには「見出し」や「表」の印がないので、文字の大きさと位置、罫線から推測する。推測できなかったものは必ず知らせる。
座標は左上が原点で、下が正。行の y は文字の基線。
"""
import re
import unicodedata
from collections import Counter
from types import SimpleNamespace as NS

from ..core import Tool, UserError, field, register
from ..pdf import layout
from .d_office import square, to_md

BULLET = re.compile(r"(?:[・•●○◆◇▪▫►▶➢➤✓‣◦\uf000-\uf0ff]\s*|[-–*]\s+)(?=\S)")
NUMBER = re.compile(r"(?:第\s*[\d一二三四五六七八九十百]+\s*[編部章節款条項]|[(（]?\d{1,3}[)）.．]|\d{1,2}(?:[.．]\d{1,2})+|[(（][一二三四五六七八九十ア-ンa-zA-Z][)）]|[①-⑳]|[一二三四五六七八九十]{1,3}[、.．])\s*(?=\D|$)")
CHAPTER = re.compile(r"第\s*[\d一二三四五六七八九十百]+\s*([編部章節款])|(\d{1,2}(?:[.．]\d{1,2})*)[.．\s](?=\s*\D)")
LEADER = re.compile(r"(?:[.．・…‥]\s*){4,}\s*[\divxIVX]+$")
PAGE_NO = re.compile(r"(?:[-–—―(（]\s*|(?:p|page|ページ)\.?\s*)?(\d{1,4})(?:\s*[-–—―)）]|\s*(?:/|of)\s*\d{1,4}|\s*(?:ページ|頁))?", re.I)
FIGURE = re.compile(r"[\s\d.,%％+\-–−－△▲▼()（）*…円]+")
END = "。．.!?!?」』)）:："


def cjk(c):
    return ord(c) > 0x2E7F and not 0x1D400 <= ord(c) <= 0x1D7FF or c in "、。・…―“”‘’"


def join(a, b):
    """折り返した2行をつなぐ。日本語は空白なし、英単語どうしは空白あり。"""
    if not a or not b:
        return a + b
    if a[-1] == "-" and re.search(r"[A-Za-z]-$", a) and b[0].islower():
        return a[:-1] + b
    return a + ("" if cjk(a[-1]) or cjk(b[0]) else " ") + b


def clean(c):
    """見た目が同じ部首用の文字(⽇、⽂ など)を、ふつうの漢字に直す。検索で見つからなくなるため。"""
    return unicodedata.normalize("NFKC", c) if "\u2f00" <= c <= "\u2fdf" else c


def escape(s, cell=False):
    s = re.sub(r"([\\`*<])", r"\\\1", s)
    s = re.sub(r"&(?=#?\w+;)", "&amp;", s).replace("](", "]\\(").replace("~~", "\\~~")
    s = re.sub(r"(?<!\w)_(?=\w)|(?<=\w)_(?!\w)", r"\\_", s)
    return s if cell else re.sub(r"(?m)^(\s*)(#{1,6}(?=\s|$)|[-+](?=\s|$)|>|={2,}\s*$|-{2,}\s*$)", r"\1\\\2", s)


# ---- 文字 → 行 ----
def pieces(chars):
    """書かれた順に続いている文字を、ひと続きの断片にする。"""
    out, seen = [], {}
    for c in chars:
        key = c.c, round(c.y / 2)
        if any(abs(c.x0 - x) < c.size * .15 and abs(c.y - y) < c.size * .15 for x, y in seen.get(key, ())):
            continue                                # 太く見せるための二重書き
        seen.setdefault(key, []).append((c.x0, c.y))
        f = out[-1] if out else None
        em = max(c.size, f.size) if f else 0
        small = min(c.size, f.size) if f else 0
        lift = (f.y - c.y) * (1 if c.size < f.size else -1) if f else 0      # 上付きの注番号などは、少し上にある
        if f and (abs(c.y - f.y) < .35 * em or small < .8 * em and -.2 * em < lift < .7 * em and abs(c.x0 - f.x1) < .5 * em) and -.6 * em < c.x0 - f.x1 < 1.5 * em:
            gap = c.x0 - f.x1
            wide = cjk(c.c) or cjk(f.text[-1])
            f.text += (" " if gap > em * (.45 if wide else .15) or c.space and (gap > .1 * em or not wide) else "") + clean(c.c)
            f.x1 = max(f.x1, c.x1)
            if c.size > f.top:
                f.top, f.y = c.size, c.y
        else:
            f = NS(text=clean(c.c), x0=c.x0, x1=c.x1, y=c.y, sizes=Counter(), fonts=Counter(), bolds=0, n=0, size=c.size, top=c.size)
            out.append(f)
        f.sizes[round(c.size * 2) / 2] += 1
        f.fonts[c.font] += cjk(c.c) or .01             # 英数字だけ別の書体にしていることが多い
        f.bolds += c.bold
        f.n += 1
        f.size = f.sizes.most_common(1)[0][0] or c.size
    return out


def rows(parts):
    """同じ高さの断片を、1つの行にまとめる。離れているところはタブにする。"""
    out = []
    for p in sorted(parts, key=lambda p: p.y):
        r = next((r for r in out[-3:] if abs(r[0].y - p.y) < .5 * min(r[0].size, p.size)), None)
        r.append(p) if r else out.append([p])
    done = []
    for r in out:
        r.sort(key=lambda p: p.x0)
        text = r[0].text
        for a, b in zip(r, r[1:]):
            gap, em = b.x0 - a.x1, max(a.size, b.size)
            label = a is r[0] and (BULLET.fullmatch(a.text + "\0") or NUMBER.fullmatch(a.text) or re.fullmatch(r"[\d.]+", a.text)) and gap < 4 * em
            text += (" " if label else "\t" if gap > 1.5 * em else " " if gap > .3 * em and not (cjk(a.text[-1]) and cjk(b.text[0])) else "") + b.text
        main = max(r, key=lambda p: p.n)
        done.append(NS(text=text, x0=r[0].x0, x1=max(p.x1 for p in r), y=main.y, size=main.size, font=main.fonts.most_common(1)[0][0], n=sum(p.n for p in r),
                       bold=sum(p.bolds for p in r) > .8 * sum(p.n for p in r)))
    return done


# ---- 罫線 → 表 ----
def merge(lines, near=2.5):
    """(位置, 始点, 終点) の線を、同じ位置で続いているものどうしつなぐ。"""
    groups = []
    for p, a, b in sorted(lines):
        if groups and p - groups[-1][0][0] <= near:
            groups[-1].append((p, a, b))
        else:
            groups.append([(p, a, b)])
    out = []
    for g in groups:
        at = sum(p for p, _, _ in g) / len(g)
        g = sorted((a, b) for _, a, b in g)
        a, b = g[0]
        for c, d in g[1:]:
            if c <= b + near:
                b = max(b, d)
            else:
                out.append((at, a, b))
                a, b = c, d
        out.append((at, a, b))
    return [(p, a, b) for p, a, b in out if b - a > 5]


def positions(values, near=3):
    out = []
    for v in sorted(values):
        if not out or v - out[-1] > near:
            out.append(v)
    return out


def grids(page):
    """つながった罫線のまとまりごとの格子。多すぎて調べられないときは None。"""
    flat, up = [], []
    for x0, y0, x1, y1 in page.lines:
        if abs(y1 - y0) < 1:
            flat.append(((y0 + y1) / 2, min(x0, x1), max(x0, x1)))
        elif abs(x1 - x0) < 1:
            up.append(((x0 + x1) / 2, min(y0, y1), max(y0, y1)))
    flat, up = merge(flat), merge(up)
    if len(flat) * len(up) > 1_000_000:
        return None
    group = list(range(len(flat) + len(up)))

    def top(i):
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i
    for i, (y, a, b) in enumerate(flat):
        for j, (x, c, d) in enumerate(up, len(flat)):
            if a - 3 <= x <= b + 3 and c - 3 <= y <= d + 3:
                group[top(i)] = top(j)
    sets = {}
    for i in range(len(group)):
        sets.setdefault(top(i), ([], []))[i >= len(flat)].append((flat + up)[i])
    out = []
    for hs, vs in sets.values():
        if not hs or not vs:
            continue
        # 左右の外枠がない表もあるので、横線の端も列の境にする
        xs = positions([v[0] for v in vs] + [min(h[1] for h in hs), max(h[2] for h in hs)])
        ys = positions([h[0] for h in hs] + [min(v[1] for v in vs), max(v[2] for v in vs)])
        if len(xs) > 2 and len(ys) > 2:
            out.append(NS(xs=xs, ys=ys, hs=hs, vs=vs, chars=[], x0=xs[0], x1=xs[-1], y0=ys[0], y1=ys[-1]))
    return sorted(out, key=lambda g: (g.x1 - g.x0) * (g.y1 - g.y0))


def slot(edges, v):
    return next((i for i in range(len(edges) - 1) if edges[i] <= v < edges[i + 1]), None)


def tokens(chars):
    """空きで区切った、ひと続きの文字。"""
    out = []
    for c in sorted(chars, key=lambda c: (round(c.y / c.size), c.x0)):
        w = out[-1] if out else None
        if w and abs(c.y - w.y) < .4 * c.size and c.x0 - w.x1 < .4 * c.size:
            w.text, w.x1 = w.text + c.c, max(w.x1, c.x1)
            w.chars.append(c)
        else:
            out.append(NS(text=c.c, x0=c.x0, x1=c.x1, y=c.y, chars=[c]))
    return out


def split(text, keys, r):
    """横の罫線を省いた表では、1つのマスに何行分もの値が入っている。数字の列の高さがそろっていれば、行の境の高さを返す。"""
    whole = [-1e9, 1e9]
    cols = [text[k] for k in dict.fromkeys(keys) if k in text and k[0] == r and len(text[k]) > 1]
    figures = [c for c in cols if sum(bool(FIGURE.fullmatch(x.text)) for x in c) > .7 * len(c)]
    if len(cols) < 2 or not figures:
        return whole
    base = max(cols, key=len)
    near = lambda x: any(abs(x.y - y.y) < .5 * x.size for y in base)
    if not all(near(x) for c in figures for x in c) or max(len(c) for c in figures if c is not base or len(figures) == 1) < .6 * len(base):
        return whole
    return [-1e9] + [(a.y + b.y) / 2 for a, b in zip(base, base[1:])] + [1e9]


def wrap(lines, left, right):
    """マスの中で折り返した文をつなぐ。左右いっぱいに書かれた行だけを、折り返しとみなす。"""
    s, last = "", None
    for x in lines:
        full = last and right - last.x1 < 1.4 * last.size and last.x0 - left < 1.4 * last.size and x.x0 - left < 1.4 * x.size
        if full and not any(BULLET.match(x.text) or NUMBER.match(x.text) or FIGURE.fullmatch(y.text) for y in (x, last)):
            s = join(s, x.text)
        else:
            s += ("\n" if s else "") + x.text
        last = x
    return escape(s.replace("\t", " "), True)


def fill(g):
    """格子に文字を入れて、行の並びにする。表に見えなければ None。結合したセルには同じ文字を入れる。"""
    nr, nc = len(g.ys) - 1, len(g.xs) - 1
    if nr * nc > 20000:
        return None
    cell = {(r, c): (r, c) for r in range(nr) for c in range(nc)}

    def top(k):
        while cell[k] != k:
            k = cell[k]
        return k
    wall = lambda lines, at, mid: any(abs(p - at) <= 3 and a - 1 <= mid <= b + 1 for p, a, b in lines)
    for r in range(nr):
        for c in range(nc):
            if c + 1 < nc and not wall(g.vs, g.xs[c + 1], (g.ys[r] + g.ys[r + 1]) / 2):
                cell[top((r, c + 1))] = top((r, c))
            if r + 1 < nr and not wall(g.hs, g.ys[r + 1], (g.xs[c] + g.xs[c + 1]) / 2):
                cell[top((r + 1, c))] = top((r, c))
    inside, right, parts = {}, {}, {}
    for c in g.chars:
        k = slot(g.ys, c.y - c.size * .35), slot(g.xs, (c.x0 + c.x1) / 2)
        if None in k:
            return None
        inside.setdefault(top(k), []).append(c)
    for k, chars in list(inside.items()):           # 縦の罫線を省いた行でも、数字が列にそろっていれば列ごとに分ける
        span = [c for c in range(k[1], nc) if top((k[0], c)) == k]
        if len(span) > 1:
            words = tokens(chars)
            at = [slot(g.xs, (w.x0 + w.x1) / 2) for w in words]
            if len(set(at)) >= max(2, .6 * len(span)) and all(FIGURE.fullmatch(w.text) and w.x0 > g.xs[c] - 3 and w.x1 < g.xs[c + 1] + 3 for w, c in zip(words, at)):
                for r, c in [x for x in cell if top(x) == k]:
                    parts[r, c] = k[0], c
                cell.update(parts)
                parts.clear()
                del inside[k]
                for w, c in zip(words, at):
                    inside.setdefault((k[0], c), []).extend(w.chars)
    for r, c in cell:
        right[top((r, c))] = max(right.get(top((r, c)), 0), g.xs[c + 1])
    if len(inside) < 2 or len(inside) < .15 * len(right):
        return None                                 # グラフの目盛りや飾りの枠
    text = {k: rows(pieces(chars)) for k, chars in inside.items()}
    table = []
    for r in range(nr):
        keys = [top((r, c)) for c in range(nc)]
        steps = split(text, keys, r)
        for a, b in zip(steps, steps[1:]):
            line = []
            for c, k in enumerate(keys):
                got = text.get(k, [])
                if len(steps) > 2 and k[0] == r and top((min(r + 1, nr - 1), c)) != k or len(steps) > 2 and r == nr - 1 and k[0] == r:
                    got = [x for x in got if a <= x.y < b]
                s = wrap(got, g.xs[k[1]], right[k])
                line.append("" if len(s) > 40 and c and keys[c - 1] == k else s)       # 長い文は、結合したセルでもくり返さない
            table.append(line)
    table = square(table)
    if not table:
        return None
    table = [r for r in table if any(r)]
    keep = [i for i in range(nc) if any(r[i] for r in table)]
    # 結合だけでできた、となりとまったく同じ列や行は1つにする
    keep = [i for n, i in enumerate(keep) if not n or any(r[i] != r[keep[n - 1]] for r in table)]
    table = [[r[i] for i in keep] for r in table]
    table = [r for i, r in enumerate(table) if not i or r != table[i - 1] or len(set(r)) > 1]
    return table if len(table) > 1 and len(keep) > 1 else None


# ---- 読む順 ----
def order(items, em):
    """段組みを見つけて、段の並びにする。段をまたぐもの(題や大きな表)があれば、その前後で分ける。"""
    if len(items) > 5:
        x0, x1 = min(i.x0 for i in items), max(i.x1 for i in items)
        best = None
        for edge in {round(i.x1) for i in items if x0 + 10 * em < i.x1 < x1 - 10 * em}:
            left, right = [i for i in items if i.x1 <= edge + 1], [i for i in items if i.x0 > edge + em]
            if len(left) < 3 or len(right) < 3 or len(left) + len(right) < .6 * len(items):
                continue
            a, b = max(i.x1 for i in left), min(i.x0 for i in right)
            if not (prose(left, em) and prose(right, em)):
                continue
            if min(max(i.y for i in left), max(i.y for i in right)) - max(min(i.y for i in left), min(i.y for i in right)) < 2 * em:
                continue                            # 横に並んでいない
            if not best or (len(left) + len(right), b - a) > best[0]:
                best = (len(left) + len(right), b - a), a, b
        if best:
            _, a, b = best
            out, band = [], []

            def close():
                for side in ([i for i in band if i.x1 <= a + 1], [i for i in band if i.x1 > a + 1]):
                    if side:
                        out.extend(order(side, em))
                band.clear()
            wide = []
            for i in sorted(items, key=lambda i: i.y):
                if i.x1 <= a + 1 or i.x0 >= b - 1:
                    if wide:
                        out.append(wide)
                        wide = []
                    band.append(i)
                else:
                    close()
                    wide.append(i)
            close()
            return out + ([wide] if wide else [])
    return [items]


def prose(side, em):
    """文章の段か。項目名と値が並んだだけのものを、段組みと間違えないため。"""
    side = [i for i in side if not hasattr(i, "table")] or side
    width = max(i.x1 for i in side) - min(i.x0 for i in side)
    lines = {}
    for i in side:                                  # 数式などで途切れた行も、1行として長さを見る
        lines.setdefault(round(i.y / em * 1.5), []).append(i)
    lengths = sorted(max(i.x1 for i in v) - min(i.x0 for i in v) for v in lines.values())
    return width > 12 * em and lengths[len(lengths) // 2] > .6 * width


# ---- 行 → 見出し、段落 ----
def roman(s):
    if not re.fullmatch(r"(?i)x{0,3}(ix|iv|v?i{0,3})", s):
        return 0
    v = [dict(i=1, v=5, x=10)[c] for c in s.lower()]
    return sum(-a if a < b else a for a, b in zip(v, v[1:] + [0]))


def strip_edges(pages, body):
    """上下の端でくり返す文とページ番号を取り除き、取り除いた文を返す。"""
    seen, gone = {}, Counter()
    for n, p in enumerate(pages, 1):
        for f in p.parts:
            if (f.y < p.height * .13 or f.y > p.height * .86) and f.size <= body * 1.3:
                side = f.y < p.height / 2
                seen.setdefault((side, re.sub(r"\s", "", f.text)), {}).setdefault(n, []).append(f)
                m = PAGE_NO.fullmatch(f.text.strip())
                value = int(m[1]) if m else roman(f.text.strip().strip("-－ "))
                if value:
                    seen.setdefault((side, "番号", value - n), {}).setdefault(n, []).append(f)
    need, drop = max(3, .4 * len(pages)), set()
    for key, hits in seen.items():
        number = len(key) == 3
        if len(hits) >= need or number and len(pages) < 6 and (len(hits) == len(pages) > 1 or key[2] == 0 and all(f.y > pages[n - 1].height * .86 for n, v in hits.items() for f in v)):
            for v in hits.values():
                drop |= {id(f) for f in v}
            gone["ページ番号" if number else next(iter(hits.values()))[0].text.strip()] += 1
    for p in pages:
        p.parts = [f for f in p.parts if id(f) not in drop]
    return list(gone)


class Levels:
    """見出しの段を、文書全体の文字の大きさから決める。"""
    def __init__(self, pages):
        count, bold, fonts = Counter(), Counter(), Counter()
        for p in pages:
            for f in p.parts:
                count.update(f.sizes)
                bold[f.size] += f.bolds
                fonts.update(f.fonts)
        self.body = max(count, key=lambda s: (count[s], -s)) if count else 10
        self.bold = bold[self.body] > .5 * count[self.body]
        self.font = fonts.most_common(1)[0][0] if fonts else ""
        self.sizes = []

    def big(self, r):
        return r.size >= self.body * 1.15 and len(r.text) <= 80 and "\t" not in r.text and not r.text.endswith(("。", "、")) and re.search(r"[^\W\d_]", r.text) and not LEADER.search(r.text)

    def learn(self, all_rows):
        for s in sorted({r.size for r in all_rows if self.big(r)}, reverse=True):
            if not self.sizes or s < self.sizes[-1] * .94:
                self.sizes.append(s)

    def of(self, r):
        if self.big(r):
            return min(sum(r.size < s * .94 for s in self.sizes) + 1, 3)
        if (r.bold and not self.bold or r.font != self.font) and r.size >= self.body * .95 and len(r.text) <= 40 and "\t" not in r.text and not r.text.endswith("。") and not LEADER.search(r.text):
            if m := CHAPTER.match(r.text):
                return min(len(self.sizes) + ("編部章節款".index(m[1]) // 3 if m[1] else len(re.findall("[.．]", m[2]))) + 1, 5)
        return 0


def blocks(col, levels, seen):
    """1つの段を、出てきた順の (種類, 値..., 続きがありそうか) にする。"""
    lines = rows([i for i in col if not hasattr(i, "table")])
    tables = [i for i in col if hasattr(i, "table")]
    edge = max((r.x1 for r in lines), default=0)
    left = min((r.x0 for r in lines), default=0)
    reach, steps, start = {}, {}, 0                            # 行ごとの右端。横に図があっても迷わないよう、続いた行の中で一番右を使う
    for i, r in enumerate(lines, 1):
        if i == len(lines) or abs(lines[i].size - r.size) > 1 or lines[i].y - r.y > 2.6 * r.size:
            local = max(x.x1 for x in lines[start:i])
            for x in lines[start:i]:
                reach[id(x)] = local if i - start > 1 and local - left > 20 * r.size else edge
                gaps = sorted(b.y - a.y for a, b in zip(lines[start:i], lines[start + 1:i]) if b.y > a.y)
                steps[id(x)] = gaps[(len(gaps) - 1) // 2] if gaps else 1.8 * r.size         # ふつうの行送り。これより離れたら別の段落
            start = i
    after = {id(a): b for a, b in zip(lines, lines[1:])}
    out, run = [], []                               # run: 列が空いた行の続き
    last = None

    def flush():
        if run:
            if len(run) > 2:
                seen["loose"] += 1
            out.append(NS(kind="text", level=0, text="\n".join(r.text for r in run), open=False, fresh=True, size=run[0].size))
            run.clear()
    for r in sorted(lines + tables, key=lambda r: r.y):
        if hasattr(r, "table"):
            flush()
            out.append(NS(kind="table", rows=r.table, open=False))
            last = None
            continue
        if "\t" in r.text:
            if run and r.y - run[-1].y > 3 * r.size:
                flush()
            run.append(r)
            last = None
            continue
        flush()
        em, head, mark, number = r.size, levels.of(r), BULLET.match(r.text), NUMBER.match(r.text)
        b = out[-1] if out else None
        same = last and b and abs(last.size - em) < .08 * em + .3 and r.y - last.y < max(steps[id(last)] * 1.3, 1.3 * em) and not LEADER.search(last.text)
        same = same and (last.font == r.font or not (cjk(last.text[-1]) and cjk(r.text[0])))      # 書体が変わったら、見出しと本文
        word = 1.7 * em if cjk(r.text[0]) else (len(r.text.split()[0]) * .5 + 1) * em
        full = last and reach[id(last)] - last.x1 < word and last.x1 - last.x0 > .3 * (edge - left)
        if same and full and not mark and not number and not LEADER.search(r.text):
            hang = b.kind == "list" or b.numbered   # 箇条書きの2行目以降は、字下げされていてもつなぐ
            below = after.get(id(r))
            if hang and b.lines == 1 and below and r.x0 - below.x0 > .7 * em and below.y - r.y < 2.6 * em:
                hang = False                        # 次の行が左に戻るなら、字下げした新しい段落の始まり
            if (b.kind == "head") == bool(head) and (hang and b.lines == 1 or r.x0 - b.left < .7 * em):
                b.text = join(b.text, r.text)
                b.left, b.lines = min(b.left, r.x0) if b.lines > 1 or not hang else r.x0, b.lines + 1
                last = r
                b.end = r
                continue
        text = r.text
        kind = "head" if head else "list" if mark else "text"
        if kind == "list":
            text = text[mark.end():]
        out.append(NS(kind=kind, level=head, text=text, x0=r.x0, left=r.x0, lines=1, numbered=bool(number), size=em, end=r, open=False,
                      fresh=bool(mark or number or head) or r.x0 - left > .7 * em))
        last = r
    flush()
    for b in out:                                   # 行の終わりまで文字があり、文が終わっていなければ、次の段やページに続く
        if b.kind in ("text", "list") and hasattr(b, "end"):
            b.open = reach[id(b.end)] - b.end.x1 < 1.7 * b.size and b.text[-1] not in END and not LEADER.search(b.text)
    if tables and out[-1].kind == "table":
        out[-1].open = False
    stack = []
    for b in out:                                   # 箇条書きの深さは、字下げの順で決める
        if b.kind != "list":
            stack = stack if b.kind == "text" and stack and hasattr(b, "x0") and b.x0 > stack[0] + b.size else []
            continue
        while stack and b.x0 < stack[-1] - .5 * b.size:
            stack.pop()
        if not stack or b.x0 > stack[-1] + .5 * b.size:
            stack.append(b.x0)
        b.level = min(len(stack) - 1, 5)
    return out


def upright(chars):
    """縦書きのページは、1列を1行にして、書かれた順に並べる。"""
    out, last = [], None
    for c in chars:
        if last and abs(c.x0 - last.x0) < .6 * c.size and -.5 * c.size < c.y - last.y < 2.5 * c.size:
            out[-1] += clean(c.c)
        else:
            out.append(clean(c.c))
        last = c
    return "\n".join(out)


def is_vertical(chars):
    down = across = 0
    for a, b in zip(chars, chars[1:]):
        dx, dy = abs(b.x0 - a.x0), b.y - a.y
        down += dx < .3 * a.size and .5 * a.size < dy < 2 * a.size
        across += abs(dy) < .3 * a.size and dx < 2 * a.size
    return down > across and down > 5


def convert(path, trim=True, marks=True, tick=lambda i, n: None):
    """(to_md に渡す並び, 知らせること)。seen の値は、ページ番号の並びか件数。"""
    n, read = layout(path)
    pages, seen = [], dict(blank=[], vertical=[], broken=[], lost=[], complex=[], images=0, loose=0, trimmed=[])
    for no, p in enumerate(read(), 1):
        tick(no, n)
        seen["images"] += p.images
        page = NS(no=no, height=p.height, parts=[], tables=[], extra="", vertical=False)
        pages.append(page)
        if not p.chars:
            seen["blank"].append(no)
            continue
        odd = sum(c.bad or c.c in "\0\ufffd" or "\ue000" <= c.c <= "\uefff" for c in p.chars)
        if odd > max(3, .02 * len(p.chars)):
            seen["lost" if odd > .4 * len(p.chars) else "broken"].append(no)
            if odd > .4 * len(p.chars):             # 書体に文字の対応表がない。意味のない文字列になるので出さない
                continue
        chars = [c._replace(c="□") if c.c in "\0\ufffd" else c for c in p.chars]
        if is_vertical(chars):
            seen["vertical"].append(no)
            page.vertical, page.extra = True, upright(chars)
            continue
        flat = [c for c in chars if c.level]
        page.extra = "".join((" " if c.space else "") + clean(c.c) for c in chars if not c.level)      # 斜めの透かしや、横倒しの文字
        found = grids(p)
        if found is None:
            seen["complex"].append(no)
        for g in found or []:
            g.chars = [c for c in flat if g.x0 <= (c.x0 + c.x1) / 2 < g.x1 and g.y0 <= c.y - c.size * .35 < g.y1]
            if g.chars and (table := fill(g)):
                page.tables.append(NS(table=table, x0=g.x0, x1=g.x1, y=g.y0))
                used = {id(c) for c in g.chars}
                flat = [c for c in flat if id(c) not in used]
        page.parts = pieces(flat)
    levels = Levels(pages)
    if trim:
        seen["trimmed"] = strip_edges(pages, levels.body)
    for p in pages:
        p.cols = order(p.parts + p.tables, levels.body)
    levels.learn(r for p in pages for col in p.cols for r in rows([i for i in col if not hasattr(i, "table")]))
    items, last = [], None                          # last: 次の段やページに続きそうな段落
    for p in pages:
        first = True
        for col in p.cols:
            found = blocks(col, levels, seen) if col else []
            if found and last and last.open and found[0].kind == "text" and not found[0].fresh and abs(found[0].size - last.size) < .6:
                b = found.pop(0)
                last.text = join(last.text, b.text)
                last.open = b.open
                if found:
                    last = None
            if found and first:
                if marks:
                    items.append(NS(kind="page", no=p.no))
                first = False
            items += found
            if found:
                last = found[-1]
        if p.extra:
            if marks and first:
                items.append(NS(kind="page", no=p.no))
                first = False
            items.append(NS(kind="text", text=p.extra))
            last = None
        if first and marks:
            items.append(NS(kind="page", no=p.no))
        if not p.parts and not p.tables:
            last = None
    out = []
    for b in items:
        if b.kind == "page":
            out.append(("page", b.no))
        elif b.kind == "table":
            out.append(("table", b.rows))
        elif b.kind == "text":
            out.append(("text", escape(b.text)))
        else:
            out.append((b.kind, b.level, escape(b.text)))
    return n, out, seen


def nums(pages):
    return "、".join(map(str, pages[:10])) + (" ほか" if len(pages) > 10 else "") + "ページ"


@register
class PdfMarkdown(Tool):
    id = "pdfmd"
    name = "PDFをMarkdownにする"
    short = "PDFのMarkdown"
    group = "読み取り"
    summary = "文字の情報があるPDFを、見出しや表の形を記号で残したテキスト(Markdown)にします。AIに読ませるときや検索に向きます。スキャンしたPDFには使えません。"
    topic = "markdown"
    accept = (".pdf",)
    fields = (
        field("trim", "くり返すヘッダー、フッター、ページ番号を除く", "bool", True),
        field("marks", "元のページ番号を残す", "bool", True, help="「<!-- 3ページ -->」の形で入れます。Markdownを表示したときには見えません。"),
    )

    def run(self, job, files, opts):
        done = chars = tables = 0
        for i, f in enumerate(files):
            job.progress(i, len(files), f.name)
            try:
                n, items, seen = convert(f, opts["trim"], opts["marks"], lambda p, n: job.progress(i, len(files), f"{f.name} {p}/{n}ページ"))
                if len(seen["blank"]) + len(seen["lost"]) == n and seen["lost"]:
                    raise UserError(f"{f.name}: 書体の情報が足りず、文字を正しく取り出せないPDFです。「画像・PDFの文字読み取り」を使ってください。")
                if len(seen["blank"]) == n:
                    raise UserError(f"{f.name}: 文字の情報がないPDF(スキャンした画像など)です。「画像・PDFの文字読み取り」を使ってください。")
            except UserError as e:
                job.warn(f"{e} 結果に含めていません。")
                continue
            for key, text in (("blank", "文字の情報がないページがあります({})。必要なら「画像・PDFの文字読み取り」を使ってください。"),
                              ("lost", "文字を正しく取り出せないページは、中身を入れていません({})。「画像・PDFの文字読み取り」を使ってください。"),
                              ("broken", "正しく取り出せない文字があるページがあります({})。原本と見比べ、読めなければ「画像・PDFの文字読み取り」を使ってください。"),
                              ("vertical", "縦書きのページは、見出しや段落に分けていません({})。順番が乱れていたら「画像・PDFの文字読み取り」を使ってください。"),
                              ("complex", "線が多すぎるページでは、表を探していません({})。")):
                if seen[key]:
                    job.warn(f"{f.name}: " + text.format(nums(seen[key])))
            if seen["loose"]:
                job.warn(f"{f.name}: 罫線のない表のような部分が{seen['loose']}か所あります。表にはせず、列の間をタブで空けました。")
            if seen["images"] and len(seen["blank"]) < n:
                job.warn(f"{f.name}: 画像が{seen['images']}個あります。画像の中の文字は取り出していません。")
            if seen["trimmed"]:
                job.warn(f"{f.name}: ヘッダーやフッターとみて除きました: " + "、".join(f"「{t[:30]}」" for t in seen["trimmed"][:5]) + (" ほか" if len(seen["trimmed"]) > 5 else ""))
            md = to_md(items)
            done += 1
            chars += sum(len(v[-1]) for k, *v in items if k in ("head", "list", "text")) + sum(len(c) for k, *v in items if k == "table" for r in v[0] for c in r)
            tables += sum(k == "table" for k, *_ in items)
            job.out(f.stem + ".md").write_bytes(md.encode("utf-16", "surrogatepass").decode("utf-16", "replace").encode())
            if job.preview is None:
                job.preview = dict(kind="text", text=md[:1200], more=len(md) > 1200)
        if not done:
            raise UserError("変換できたファイルがありませんでした。" + (job.warnings[-1] if job.warnings else ""))
        job.summary = f"{len(files)}件中{done}件のPDFを、Markdownにしました({chars:,}文字、表{tables}個)。"
        job.progress(len(files), len(files))
