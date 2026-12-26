"""PDFの結合、分割、抜き出し、回転、画像との変換、文字の取り出し。"""
import re
import unicodedata

from .. import config
from ..core import Tool, UserError, field, log_error, register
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


@register
class Pdf(Tool):
    id = "pdf"
    name = "PDFをまとめる・分ける・変換する"
    short = "PDFの操作"
    group = "PDF"
    summary = "PDFの結合や分割、ページの抜き出し、画像との変換、文字の取り出しをします。"
    accept = (".pdf", *IMAGES)
    fields = (
        field("action", "すること", "select", "merge", [
            ("merge", "1つのPDFにまとめる(画像も入れられる)"), ("split", "PDFを分ける"), ("extract", "ページを抜き出す"), ("rotate", "ページを回転する"),
            ("image", "PDFを画像にする"), ("frompic", "画像を1件ずつPDFにする"), ("text", "PDFの文字を取り出す")],
              help="まとめるときは、ファイルの一覧の順につなぎます。"),
        field("every", "何ページごとに分けるか", "text", "1", when={"action": ["split"]}),
        field("pages", "ページ", "text", "", when={"action": ["extract", "rotate", "image"]}, help="例: 1-3,5。「8-」は8ページから最後までです。空欄なら全ページです。"),
        field("angle", "回転", "select", "90", [("90", "右に90度"), ("180", "180度"), ("270", "左に90度")], when={"action": ["rotate"]}),
        field("format", "画像の形式", "select", "png", [("png", "PNG(文字がくっきり)"), ("jpg", "JPEG(小さい)")], when={"action": ["image"]}),
        field("dpi", "画像の精細さ", "select", "150", [("96", "96dpi(画面用)"), ("150", "150dpi(標準)"), ("300", "300dpi(印刷用)")], when={"action": ["image"]}),
    )

    def run(self, job, files, opts):
        act = opts["action"]
        want = None if act == "merge" else IMAGES if act == "frompic" else (".pdf",)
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
        from pypdf import PdfReader, PdfWriter
        w = PdfWriter()

        def one(f, i):
            if f.suffix.lower() == ".pdf":
                r = open_pdf(f)
            else:
                tmp = job.dir / f"img{i}.pdf"
                images_to_pdf(self.pictures(f), tmp)
                r = PdfReader(str(tmp))
            w.append(r, outline_item=f.stem)
            return True
        good = self.each(job, files, one)
        n = len(w.pages)
        save(job, "まとめ.pdf", w)
        return f"{good}件を、{n}ページの1つのPDFにまとめました。"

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
