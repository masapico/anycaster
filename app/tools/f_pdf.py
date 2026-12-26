"""PDFの結合、分割、抜き出し、回転、並べ替え、ページ番号、画像との変換、文字の取り出し。"""
import io
import re
import unicodedata

from .. import config
from ..core import Cancelled, Tool, UserError, field, log_error, register
from ..pdf import IMAGES, images_to_pdf, jpeg, pages, texts


def pick(spec, n, name):
    """「1-3,5,8-」を、0から数えたページの並びにする。空欄なら全ページ。書いた順のまま返す。"""
    spec = unicodedata.normalize("NFKC", spec).replace("、", ",").strip(" ,")
    if not spec:
        return list(range(n))
    out = []
    for part in spec.split(","):
        m = re.fullmatch(r"\s*(\d+)\s*(?:([-~ー〜])\s*(\d*))?\s*", part)
        if not m:
            raise UserError("ページは「1-3,5」や「8-」(8ページから最後まで)のように入れてください。")
        a = int(m[1])
        b = (int(m[3]) if m[3] else n) if m[2] else a
        if not 1 <= a <= b <= n:
            raise UserError(f"{name}: 「{part.strip()}」にあたるページがありません(全{n}ページ)。")
        out += range(a - 1, b)
    return out


def open_pdf(f):
    from pypdf import PdfReader
    try:
        r = PdfReader(str(f))
        locked = r.is_encrypted
        if not locked:
            len(r.pages)
    except Exception as e:
        log_error("pdf読み込み", e)
        raise UserError(f"{f.name}: PDFを開けません。壊れている可能性があります。")
    if locked:
        raise UserError(f"{f.name}: パスワードや編集の制限が付いています。解除してから出してください。")
    return r


def save(job, name, writer):
    with open(job.out(name), "wb") as w:
        writer.write(w)
    writer.close()


def whole(label, value, low=1):
    s = unicodedata.normalize("NFKC", value).strip()
    if not re.fullmatch(r"\d{1,5}", s) or int(s) < low:
        raise UserError(f"「{label}」は、{low}以上の数字で入れてください。")
    return int(s)


def stamp(w, opts, name):
    """ページ番号を重ねる。回転や切り抜きがあっても、画面で見たときの位置と向きに合わせる。"""
    from pypdf import PdfReader, Transformation
    from reportlab.pdfgen import canvas
    start, first = whole("最初の番号", opts["start"], 0), whole("何ページ目から入れるか", opts["first"])
    s = unicodedata.normalize("NFKC", opts["margin"]).strip()
    if not re.fullmatch(r"\d{1,3}(\.\d+)?", s):
        raise UserError("「端からの距離」は、10 や 7.5 のように数字で入れてください。")
    todo = list(w.pages)[first - 1:]
    if not todo:
        raise UserError(f"{name}: 全{len(w.pages)}ページなので、{first}ページ目からは番号を入れられません。")
    last, across = start + len(todo) - 1, opts["place"][1]
    buf, spins = io.BytesIO(), []
    cv = canvas.Canvas(buf)
    for i, p in enumerate(todo):
        m, c, unit = p.mediabox, p.cropbox, float(p.get("/UserUnit", 1))
        x0, y0, x1, y1 = (float(v) for v in (max(m.left, c.left), max(m.bottom, c.bottom), min(m.right, c.right), min(m.top, c.top)))
        pw, ph, turn = x1 - x0, y1 - y0, p.rotation % 360
        vw, vh = (ph, pw) if turn in (90, 270) else (pw, ph)
        gap, size = float(s) * 72 / 25.4 / unit, int(opts["fontsize"]) / unit
        if gap * 2 >= vw or gap + size >= vh:
            raise UserError(f"{name}: 「端からの距離」が大きすぎて、番号がページに入りません。")
        text = {"plain": "{}", "dash": "- {} -", "total": "{} / {}"}[opts["style"]].format(start + i, last)
        cv.setPageSize((vw, vh))
        cv.setFont("Helvetica", size)
        y = gap if opts["place"][0] == "b" else vh - gap - size * .72       # .72 は数字の高さ
        {"l": cv.drawString, "c": cv.drawCentredString, "r": cv.drawRightString}[across]({"l": gap, "c": vw / 2, "r": vw - gap}[across], y, text)
        cv.showPage()
        spins.append(Transformation({0: (1, 0, 0, 1, 0, 0), 90: (0, 1, -1, 0, pw, 0), 180: (-1, 0, 0, -1, pw, ph), 270: (0, -1, 1, 0, 0, ph)}[turn]).translate(x0, y0))
    cv.save()
    for p, over, t in zip(todo, PdfReader(buf).pages, spins):
        p.merge_transformed_page(over, t)
    return len(todo)


NUMBERED = [{"action": ["number"]}, {"action": ["arrange"], "numbers": [True]}]


@register
class PdfPages(Tool):
    """並べ替えの画面に出す縮小画像。受け取り口は /api/jobs/{id}/pages/{n}。"""
    id = "pdfpages"
    name = "ページの縮小画像"
    hidden = True
    accept = (".pdf", *IMAGES)

    def run(self, job, files, opts):
        found, total = [], 0
        for i, f in enumerate(files):
            job.progress(i * 100, len(files) * 100, f.name)
            n = 0
            try:
                if f.suffix.lower() == ".pdf":
                    open_pdf(f)                 # 変換のときに開けないものは、ここで知らせる
                n, draw = pages(f, 0, side=320)
                if total + n > config.MAX_EDIT_PAGES:
                    raise OverflowError
                for k, im in enumerate(draw()):
                    job.progress(i * 100 + k * 100 // n, len(files) * 100, f"{f.name} {k + 1}/{n}ページ")
                    im.thumbnail((320, 320))
                    im.save(job.out(f"{total + k:05}.jpg"), quality=78)
            except Cancelled:
                raise
            except OverflowError:
                raise UserError(f"画像を見ながら並べ替えられるのは、合計{config.MAX_EDIT_PAGES}ページまでです。先に分けてください。")
            except Exception as e:
                if not isinstance(e, UserError):
                    log_error("縮小画像", e)
                job.warn(f"{e} 一覧に出していません。" if isinstance(e, UserError) else f"{f.name}: 読めないため、一覧に出していません。")
                for k in range(n):
                    (job.outdir / f"{total + k:05}.jpg").unlink(missing_ok=True)
                n = 0
            found.append(dict(name=f.name, pages=n))        # 読めないものも数え、ファイルの番号をずらさない
            total += n
        if not total:
            raise UserError("表示できるページがありませんでした。" + (job.warnings[-1] if job.warnings else ""))
        job.preview = dict(kind="pages", files=found)


@register
class Pdf(Tool):
    id = "pdf"
    name = "PDFをまとめる・分ける・変換する"
    short = "PDFの操作"
    group = "PDF"
    summary = "PDFの結合や分割、ページの並べ替えや抜き出し、ページ番号、画像との変換、文字の取り出しをします。"
    accept = (".pdf", *IMAGES)
    fields = (
        field("action", "すること", "select", "merge", [
            ("merge", "1つのPDFにまとめる(画像も入れられる)"), ("arrange", "ページを見ながら並べ替える・回転する・抜き出す"), ("number", "ページ番号を入れる"), ("split", "PDFを分ける"), ("extract", "ページを抜き出す"), ("rotate", "ページを回転する"),
            ("image", "PDFを画像にする"), ("frompic", "画像を1件ずつPDFにする"), ("text", "PDFの文字を取り出す")],
              help="まとめるときは、ファイルの一覧の順につなぎます。"),
        field("order", "ページ", "pages", [], when={"action": ["arrange"]}),
        field("numbers", "ページ番号を入れる", "bool", False, when={"action": ["arrange"]}, help="並べ替えた後の順に入れます。"),
        field("place", "番号の位置", "select", "bc", [("bl", "下の左"), ("bc", "下の中央"), ("br", "下の右"), ("tl", "上の左"), ("tc", "上の中央"), ("tr", "上の右")], when=NUMBERED),
        field("margin", "端からの距離(mm)", "text", "10", when=NUMBERED, help="もとの文字と重なるときに変えてください。"),
        field("style", "番号の書き方", "select", "plain", [("plain", "1"), ("dash", "- 1 -"), ("total", "1 / 10(最後の番号も入れる)")], when=NUMBERED),
        field("fontsize", "番号の大きさ", "select", "10", [("8", "小さい(8ポイント)"), ("10", "標準(10ポイント)"), ("14", "大きい(14ポイント)")], when=NUMBERED),
        field("start", "最初の番号", "text", "1", when=NUMBERED),
        field("first", "何ページ目から入れるか", "text", "1", when=NUMBERED, help="表紙に入れないときは 2 にします。"),
        field("every", "何ページごとに分けるか", "text", "1", when={"action": ["split"]}),
        field("pages", "ページ", "text", "", when={"action": ["extract", "rotate", "image"]}, help="例: 1-3,5。「8-」は8ページから最後までです。空欄なら全ページです。"),
        field("angle", "回転", "select", "90", [("90", "右に90度"), ("180", "180度"), ("270", "左に90度")], when={"action": ["rotate"]}),
        field("format", "画像の形式", "select", "png", [("png", "PNG(文字がくっきり)"), ("jpg", "JPEG(小さい)")], when={"action": ["image"]}),
        field("dpi", "画像の精細さ", "select", "150", [("96", "96dpi(画面用)"), ("150", "150dpi(標準)"), ("300", "300dpi(印刷用)")], when={"action": ["image"]}),
    )

    def run(self, job, files, opts):
        act = opts["action"]
        want = None if act in ("merge", "arrange") else IMAGES if act == "frompic" else (".pdf",)
        use = [f for f in files if want is None or f.suffix.lower() in want]
        if len(use) < len(files):
            job.warn(f"{'画像' if act == 'frompic' else 'PDF'}ではない{len(files) - len(use)}件は使っていません。")
        if not use:
            raise UserError(f"{'画像' if act == 'frompic' else 'PDF'}を入れてください。")
        if act == "extract" and not opts["pages"].strip():
            raise UserError("抜き出すページを入れてください。例: 1-3,5")
        job.summary = getattr(self, "do_" + act)(job, use, opts)
        job.progress(len(use), len(use))

    @staticmethod
    def each(job, files, fn):
        """1件ずつ処理する。読めないものは知らせて飛ばす。"""
        good = 0
        for i, f in enumerate(files):
            job.progress(i, len(files), f.name)
            try:
                good += bool(fn(f, i))
            except UserError as e:
                job.warn(f"{e} 結果に含めていません。")
        if not good:
            raise UserError("変換できたファイルがありませんでした。" + (job.warnings[-1] if job.warnings else ""))
        return good

    def do_merge(self, job, files, opts):
        from pypdf import PdfWriter
        w = PdfWriter()

        def one(f, i):
            w.append(self.source(job, f, i), outline_item=f.stem)
            return True
        good = self.each(job, files, one)
        n = len(w.pages)
        save(job, "まとめ.pdf", w)
        return f"{good}件を、{n}ページの1つのPDFにまとめました。"

    def source(self, job, f, i):
        """PDFはそのまま、画像はPDFにして開く。"""
        from pypdf import PdfReader
        if f.suffix.lower() == ".pdf":
            return open_pdf(f)
        tmp = job.dir / f"img{i}.pdf"
        images_to_pdf(self.pictures(f), tmp)
        return PdfReader(str(tmp))

    def do_arrange(self, job, files, opts):
        from pypdf import PdfWriter
        order, opened, w = opts["order"], {}, PdfWriter()
        if not order:
            raise UserError("ページがありません。「ページを表示する」を押して、残すページを決めてください。")
        for k, (i, p, turn) in enumerate(order):
            job.progress(k, len(order), f"{k + 1}/{len(order)}ページ")
            if i >= len(files):
                raise UserError(f"{i + 1}件目のファイルがありません(全{len(files)}件)。")
            if i not in opened:
                opened[i] = self.source(job, files[i], i)
            if p >= len(opened[i].pages):
                raise UserError(f"{files[i].name}: {p + 1}ページ目がありません(全{len(opened[i].pages)}ページ)。")
            page = w.add_page(opened[i].pages[p])
            if turn:
                page.rotate(turn)
        n = stamp(w, opts, "並べ替え.pdf") if opts["numbers"] else 0
        save(job, "並べ替え.pdf", w)
        return f"{len(order)}ページのPDFを作りました。" + (f"{n}ページに番号を入れました。" if n else "")

    def do_number(self, job, files, opts):
        from pypdf import PdfWriter
        total = 0

        def one(f, i):
            nonlocal total
            w = PdfWriter(clone_from=open_pdf(f))
            total += stamp(w, opts, f.name)
            save(job, f"{f.stem}_番号付き.pdf", w)
            return True
        good = self.each(job, files, one)
        return f"{good}件のPDFの{total}ページに番号を入れました。"

    @staticmethod
    def pictures(f):
        try:
            for im in pages(f, 0)[1]():
                yield jpeg(im, 92)
        except UserError:
            raise
        except Exception as e:
            log_error("画像読み込み", e)
            raise UserError(f"{f.name}: 画像を読めません。大きすぎるか、壊れています。")

    def do_split(self, job, files, opts):
        from pypdf import PdfWriter
        s = unicodedata.normalize("NFKC", opts["every"]).strip()
        if not re.fullmatch(r"\d{1,5}", s) or not int(s):
            raise UserError("「何ページごとに分けるか」は、1以上の数字で入れてください。")
        k, made = int(s), 0

        def one(f, i):
            nonlocal made
            r = open_pdf(f)
            n = len(r.pages)
            if made + -(-n // k) > config.MAX_FILES:
                raise UserError(f"{f.name}: 分けたあとの件数が上限({config.MAX_FILES}件)を超えます。")
            d = len(str(n))
            for a in range(0, n, k):
                job.progress(i, len(files), f"{f.name} {a + 1}/{n}ページ")
                b = min(a + k, n)
                w = PdfWriter()
                for p in range(a, b):
                    w.add_page(r.pages[p])
                save(job, f"{f.stem}_p{a + 1:0{d}}" + (f"-{b:0{d}}" if b > a + 1 else "") + ".pdf", w)
                made += 1
            return n
        good = self.each(job, files, one)
        return f"{good}件のPDFを{made}個に分けました。"

    def do_extract(self, job, files, opts):
        from pypdf import PdfWriter
        total = 0

        def one(f, i):
            nonlocal total
            r = open_pdf(f)
            w = PdfWriter()
            picks = pick(opts["pages"], len(r.pages), f.name)
            for p in picks:
                w.add_page(r.pages[p])
            save(job, f"{f.stem}_抜き出し.pdf", w)
            total += len(picks)
            return True
        good = self.each(job, files, one)
        return f"{good}件のPDFから{total}ページを抜き出しました。"

    def do_rotate(self, job, files, opts):
        from pypdf import PdfWriter
        total = 0

        def one(f, i):
            nonlocal total
            w = PdfWriter(clone_from=open_pdf(f))
            picks = set(pick(opts["pages"], len(w.pages), f.name))
            for p in picks:
                w.pages[p].rotate(int(opts["angle"]))
            save(job, f"{f.stem}_回転.pdf", w)
            total += len(picks)
            return True
        good = self.each(job, files, one)
        return f"{good}件のPDFの{total}ページを回転しました。"

    def do_image(self, job, files, opts):
        dpi, ext, total = int(opts["dpi"]), opts["format"], 0

        def one(f, i):
            nonlocal total
            n, draw = pages(f, dpi)
            picks = pick(opts["pages"], n, f.name)
            if total + len(picks) > config.MAX_OCR_PAGES:
                raise UserError(f"{f.name}: 1回に画像にできるのは合計{config.MAX_OCR_PAGES}ページまでです。")
            for p, im in zip(picks, draw(picks)):
                job.progress(i, len(files), f"{f.name} {p + 1}/{n}ページ")
                im.save(job.out(f"{f.stem}_p{p + 1:0{len(str(n))}}.{ext}"), dpi=(dpi, dpi), **({"quality": 88} if ext == "jpg" else {}))
                total += 1
            return n
        good = self.each(job, files, one)
        return f"{good}件のPDFの{total}ページを画像にしました。"

    def do_frompic(self, job, files, opts):
        def one(f, i):
            tmp = job.dir / f"img{i}.pdf"
            images_to_pdf(self.pictures(f), tmp)
            tmp.replace(job.out(f.stem + ".pdf"))
            return True
        return f"{self.each(job, files, one)}件の画像をPDFにしました。"

    def do_text(self, job, files, opts):
        chars = 0

        def one(f, i):
            nonlocal chars
            n, read = texts(f)
            got = []
            for p, t in enumerate(read()):
                job.progress(i, len(files), f"{f.name} {p + 1}/{n}ページ")
                got.append(t.strip())
            blank = [str(p + 1) for p, t in enumerate(got) if not t]
            if len(blank) == n:
                raise UserError(f"{f.name}: 文字の情報がないPDF(スキャンした画像など)です。「文字の読み取り」を使ってください。")
            if blank:
                job.warn(f"{f.name}: 文字の情報がないページがあります({'、'.join(blank[:10])}{' ほか' if len(blank) > 10 else ''}ページ)。必要なら「文字の読み取り」を使ってください。")
            text = "\n\n".join(got)
            chars += len(text)
            if job.preview is None:
                job.preview = dict(kind="text", text=text[:1200], more=len(text) > 1200)
            job.out(f.stem + ".txt").write_bytes(text.replace("\n", "\r\n").encode("utf-8-sig", "replace"))
            return True
        return f"{self.each(job, files, one)}件のPDFから{chars:,}文字を取り出しました。"
