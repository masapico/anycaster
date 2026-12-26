"""PDFの読み取りと作成の共通部。

PDFium(pypdfium2)は同時に呼ぶと壊れるため、使うときは必ず PDFIUM を取ること。
閉じ忘れると、ロックの外で後始末が走る。開いたものはこのファイルの中で閉じる。
"""
import io
import threading

from .core import UserError

PDFIUM = threading.RLock()
IMAGES = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp", ".jp2")


def _each(path):
    """(ページ数, ページごとに関数を呼び、結果を順に返すジェネレーター)。"""
    import pypdfium2

    def load():
        try:
            return pypdfium2.PdfDocument(str(path))
        except pypdfium2.PdfiumError:
            raise UserError(f"{path.name}: PDFを開けません。パスワード付きか、壊れている可能性があります。")
    with PDFIUM:                                # 数えるだけで閉じる。使われないまま開き放しにしない
        doc = load()
        n = len(doc)
        doc.close()

    def call(fn, picks=None):
        with PDFIUM:
            doc = load()
        try:
            for i in (range(n) if picks is None else picks):
                with PDFIUM:
                    page = doc[i]
                    try:
                        out = fn(page)
                    finally:
                        page.close()
                yield out                       # ロックは放してから渡す
        finally:
            with PDFIUM:
                doc.close()
    return n, call


def _rgb(im):
    """透明な部分は白にする(そのままRGBにすると黒くなり、文字が読めない)。"""
    from PIL import Image
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
        im = im.convert("RGBA")
        im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im)
    return im.convert("RGB")


def pages(path, dpi):
    """(ページ数, RGBのPIL画像を順に返す関数)。PDFと画像のどちらも読める。関数には0から数えたページの並びを渡せる。"""
    from PIL import Image, ImageOps, ImageSequence
    Image.MAX_IMAGE_PIXELS = 120_000_000
    if path.suffix.lower() == ".pdf":
        n, call = _each(path)

        def draw(page):
            scale = min(dpi / 72, (60_000_000 / max(page.get_width() * page.get_height(), 1)) ** .5)
            bitmap = page.render(scale=scale)
            try:
                return bitmap.to_pil().convert("RGB").copy()
            finally:
                bitmap.close()
        return n, lambda picks=None: call(draw, picks)
    try:
        im = Image.open(path)
        n = getattr(im, "n_frames", 1)
    except Exception:
        raise UserError(f"{path.name}: 画像として開けません。")

    def frames(picks=None):
        with im:
            for i, fr in enumerate(ImageSequence.Iterator(im)):
                if picks is None or i in picks:
                    yield _rgb(ImageOps.exif_transpose(fr))
    return n, frames


def texts(path):
    """(ページ数, ページの文字を順に返す関数)。画像だけのページは空文字になる。"""
    n, call = _each(path)

    def read(page):
        tp = page.get_textpage()
        try:
            return tp.get_text_range().replace("\r\n", "\n").replace("\x00", "")
        finally:
            tp.close()
    return n, lambda: call(read)


def jpeg(img, quality=85):
    b = io.BytesIO()
    img.save(b, "JPEG", quality=quality)
    return b


def images_to_pdf(images, dst):
    """images: JPEGの並び。1枚を1ページにし、短辺をA4の幅に合わせる。"""
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    cv = canvas.Canvas(str(dst))
    for b in images:
        r = ImageReader(b)
        w, h = r.getSize()
        k = 595 / min(w, h)
        cv.setPageSize((w * k, h * k))
        cv.drawImage(r, 0, 0, w * k, h * k)
        cv.showPage()
    cv.save()
