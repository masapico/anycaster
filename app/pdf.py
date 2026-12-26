"""PDFの読み取りと作成の共通部。

PDFium(pypdfium2)は同時に呼ぶと壊れるため、使うときは必ず PDFIUM を取ること。
閉じ忘れると、ロックの外で後始末が走る。開いたものはこのファイルの中で閉じる。
"""
import io
import re
import threading
from collections import Counter, namedtuple
from types import SimpleNamespace

from .core import UserError

PDFIUM = threading.RLock()
IMAGES = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp", ".jp2")
BOLD = re.compile(r"(?i)bold|heavy|black|[-_ ]W[6-9]\b")
Char = namedtuple("Char", "c x0 x1 y size bold font level space bad")     # y は基線。level: 文字の向きが、ページの大半の文字と同じか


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


def pages(path, dpi, side=None):
    """(ページ数, RGBのPIL画像を順に返す関数)。PDFと画像のどちらも読める。関数には0から数えたページの並びを渡せる。
    side: PDFのとき、dpiの代わりに長辺のピクセル数で大きさを決める。"""
    from PIL import Image, ImageOps, ImageSequence
    Image.MAX_IMAGE_PIXELS = 120_000_000
    if path.suffix.lower() == ".pdf":
        n, call = _each(path)

        def draw(page):
            w, h = page.get_width(), page.get_height()
            scale = min(side / max(w, h, 1) if side else dpi / 72, (60_000_000 / max(w * h, 1)) ** .5)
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


def _size(r):
    return (r.a * r.a + r.b * r.b) ** .5, (r.c * r.c + r.d * r.d) ** .5


def _glyphs(tp):
    """(文字, 左下x, 左下y, 右上x, 右上y, 基線x, 基線y, 大きさ, 太字か, 書体, 向き, 前に空白があるか, 文字化けの疑い)。座標はPDFのまま。"""
    import ctypes as ct
    import pypdfium2.raw as R
    box, m, x, y = R.FS_RECTF(), R.FS_MATRIX(), ct.c_double(), ct.c_double()
    font, flags = ct.create_string_buffer(256), ct.c_int()
    out, space = [], False
    for i in range(tp.count_chars()):
        code = R.FPDFText_GetUnicode(tp, i)
        if R.FPDFText_IsGenerated(tp, i) == 1:      # PDFiumが補った空白と改行。位置から決め直すので使わない
            continue
        c = "-" if code in (2, 0xFFFE) else chr(code)       # 2 と FFFE は行末のハイフン
        if c.isspace():
            space = True
            continue
        if not (R.FPDFText_GetLooseCharBox(tp, i, box) and R.FPDFText_GetCharOrigin(tp, i, x, y) and R.FPDFText_GetMatrix(tp, i, m)):
            continue
        wide, tall = _size(m)
        size = R.FPDFText_GetFontSize(tp, i) * tall         # 大きさを行列で決めているPDFがある
        n = R.FPDFText_GetFontInfo(tp, i, font, 256, flags)
        name = font.raw[:max(min(n, 256) - 1, 0)].decode("utf-8", "replace")
        bold = R.FPDFText_GetFontWeight(tp, i) >= 700 or bool(BOLD.search(name))
        turn = (0 if m.a > 0 else 2) if abs(m.b) < .1 * wide else (1 if m.b > 0 else 3) if abs(m.a) < .1 * wide else None
        if size > 0:
            out.append((c, box.left, box.bottom, box.right, box.top, x.value, y.value, size, bold, name.rpartition("+")[2], turn, space, R.FPDFText_HasUnicodeMapError(tp, i) == 1))
        space = False
    return out


def _drawn(page):
    """(線の並び[(x0, y0, x1, y1)], 画像の数)。枠は4本の線、細い塗りつぶしは1本の線として返す。"""
    import ctypes as ct
    import pypdfium2.raw as R
    lines, images = [], 0

    def matrix(o):
        m = R.FS_MATRIX()
        return (m.a, m.b, m.c, m.d, m.e, m.f) if R.FPDFPageObj_GetMatrix(o, m) else (1, 0, 0, 1, 0, 0)

    def path(o, to):
        fill, stroke, x, y = ct.c_int(), R.FPDF_BOOL(), ct.c_float(), ct.c_float()
        n = R.FPDFPath_CountSegments(o)
        if not R.FPDFPath_GetDrawMode(o, fill, stroke) or not (fill.value or stroke.value) or n > 5000:
            return
        subs = []
        for i in range(n):
            s = R.FPDFPath_GetPathSegment(o, i)
            R.FPDFPathSegment_GetPoint(s, x, y)
            kind, p = R.FPDFPathSegment_GetType(s), to(x.value, y.value)
            if kind == R.FPDF_SEGMENT_MOVETO:
                subs.append([p])
            elif subs and subs[-1] is not None:
                if kind == R.FPDF_SEGMENT_LINETO:
                    subs[-1].append(p)
                else:
                    subs[-1] = None                 # 曲線を含む形は罫線ではない
                    continue
                if R.FPDFPathSegment_GetClose(s):
                    subs[-1].append(subs[-1][0])
        for ps in filter(None, subs):
            xs, ys = [p[0] for p in ps], [p[1] for p in ps]
            w, h = max(xs) - min(xs), max(ys) - min(ys)
            if len(ps) > 2 and min(w, h) <= 3:
                cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
                lines.append((min(xs), cy, max(xs), cy) if w > h else (cx, min(ys), cx, max(ys)))
            elif stroke.value:
                lines.extend((*a, *b) for a, b in zip(ps, ps[1:]))

    def walk(count, get, parent, up, depth):
        nonlocal images
        for i in range(count(parent)):
            o = get(parent, i)
            kind = R.FPDFPageObj_GetType(o)
            if kind == R.FPDF_PAGEOBJ_IMAGE:
                images += 1
            elif kind in (R.FPDF_PAGEOBJ_PATH, R.FPDF_PAGEOBJ_FORM):
                a, b, c, d, e, f = matrix(o)
                to = lambda x, y, a=a, b=b, c=c, d=d, e=e, f=f: up(a * x + c * y + e, b * x + d * y + f)
                if kind == R.FPDF_PAGEOBJ_PATH:
                    path(o, to)
                elif depth < 8:
                    walk(R.FPDFFormObj_CountObjects, R.FPDFFormObj_GetObject, o, to, depth + 1)
    walk(R.FPDFPage_CountObjects, R.FPDFPage_GetObject, page, lambda x, y: (x, y), 0)
    return lines, images


def layout(path):
    """(ページ数, ページの文字と罫線を順に返す関数)。文字が正しい向きになるように回し、左上を原点、下を正にそろえる。"""
    n, call = _each(path)

    def read(page):
        tp = page.get_textpage()
        try:
            got = _glyphs(tp)
        finally:
            tp.close()
        lines, images = _drawn(page)
        left, bottom, right, top = page.get_bbox()
        turn = Counter(g[10] for g in got if g[10] is not None).most_common(1)
        turn = turn[0][0] if turn else 0
        to = {0: lambda x, y: (x - left, top - y), 1: lambda x, y: (y - bottom, x - left),
              2: lambda x, y: (right - x, y - bottom), 3: lambda x, y: (top - y, right - x)}[turn]
        chars = []
        for c, x0, y0, x1, y1, bx, by, size, bold, font, way, space, bad in got:
            (p, _), (q, _), (start, base) = to(x0, y0), to(x1, y1), to(bx, by)
            p, q = min(p, q), max(p, q)
            if q - p < size * .05:                  # 回した文字は幅が0で返る。全角と半角の幅で補う
                p, q = start, start + size * (1 if ord(c) > 0x2E7F and not 0xFF61 <= ord(c) <= 0xFF9F else .5)
            chars.append(Char(c, p, q, base, size, bold, font, way == turn, space, bad))
        w, h = right - left, top - bottom
        return SimpleNamespace(chars=chars, lines=[(*to(a, b), *to(c, d)) for a, b, c, d in lines], images=images,
                               width=h if turn % 2 else w, height=w if turn % 2 else h)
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
