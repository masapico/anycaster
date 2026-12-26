"""画像・PDFの文字読み取り(NDLOCR-Lite)。モデルは初回に1度だけ読み込み、以後は使い回す。"""
import io
import json
import re
import sys
import threading
from pathlib import Path

from .. import config
from ..core import Tool, UserError, field, log_error, register
from ..textio import preview, write_csv, write_xlsx

SUSPECT = [re.compile(p) for p in (r"\d、\d", r"\d[,，]\d{1,2}(?!\d)", r"\d[.．]\d{3}(?=\s*円)", r"\d[,，]{2,}\d", r"\d[OoОlI|]\d")]


class Engine:
    def __init__(self):
        src = str(config.NDLOCR_DIR / "src")
        if src not in sys.path:
            sys.path.insert(0, src)
        import ocr
        import tablecenternet as tcn
        from types import SimpleNamespace
        self.ocr, self.tcn = ocr, tcn
        m, c = Path(src) / "model", Path(src) / "config"

        def model(pattern):
            hit = sorted(m.glob(pattern))
            if not hit:
                raise UserError(f"OCRのモデルが見つかりません({pattern})。")
            return str(hit[-1])
        args = SimpleNamespace(det_weights=model("deim-*.onnx"), det_classes=str(c / "ndl.yaml"), det_score_threshold=0.2,
                               det_conf_threshold=0.25, det_iou_threshold=0.2, det_overlap_threshold=0.9,
                               rec_classes=str(c / "NDLmoji.yaml"), device="cpu", enable_tcy=False)
        self.detector = ocr.get_detector(args)
        self.rec = [ocr.get_recognizer(args, model(p)) for p in ("parseq-*-24x256-30-*.onnx", "parseq-*-24x384-50-*.onnx", "parseq-*-24x768-100-*.onnx")]
        self.table = tcn.TableCenterNetRecognizer(model("tablecenternet*.onnx")).load()

    def page(self, img, name, tables):
        res = self.ocr._run_ocr_on_image_array(self.detector, *self.rec, inputname=name, img=img, outputpath="", save_viz=False)
        found = []
        if tables:
            _, found = self.tcn.infer_tables_from_page(img, res, self.table)
        return res, [g for g in (self.grid(t) for t in found) if g]

    def grid(self, t):
        cells = [c for c in t.get("cells", []) if "_grid" in c]
        if not cells:
            return None
        rows, cols = max(c["_grid"][3] for c in cells) + 1, max(c["_grid"][1] for c in cells) + 1
        g = [[""] * cols for _ in range(rows)]
        for c in sorted(cells, key=lambda c: float(c.get("score", 0))):
            lines = sorted(c.get("_ocr_lines", []), key=lambda l: (l["boundingBox"][0][1], l["boundingBox"][0][0]))
            g[c["_grid"][2]][c["_grid"][0]] = "\n".join(l["text"] for l in lines if l.get("text"))
        g = [r for r in g if any(r)]                                # 罫線の読み違いでできた空の行と列を除く
        keep = [i for i in range(cols) if any(r[i] for r in g)]
        return [[r[i] for i in keep] for r in g] or None


_engine, _lock = None, threading.Lock()


def engine():
    global _engine
    with _lock:
        if _engine is None:
            _engine = Engine()
        return _engine


@register
class Ocr(Tool):
    id = "ocr"
    name = "画像・PDFの文字読み取り"
    short = "文字の読み取り"
    summary = "スキャンや写真の文字を読み取り、選んだ形式で返します。手書きと縦書きにも対応します。"
    accept = (".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp", ".jp2")
    queue = "heavy"
    fields = (
        field("formats", "受け取る形式", "checks", ["txt", "pdf"], [
            ("txt", "テキスト"), ("pdf", "検索できるPDF"), ("xlsx", "Excel(表と本文)"), ("csv", "表だけCSV"),
            ("md", "Markdown"), ("json", "JSON(文字の位置つき)"), ("xml", "XML(文字の位置つき)")]),
        field("dpi", "PDFの読み取り精細さ", "select", "200", [("150", "150dpi(速い)"), ("200", "200dpi(標準)"), ("300", "300dpi(小さい文字向け)")],
              help="PDFを出したときだけ使います。"),
        field("merge", "複数ファイルのテキストを1つにまとめる", "bool", False),
    )

    def available(self):
        return None if (config.NDLOCR_DIR / "src" / "ocr.py").is_file() else "NDLOCR-Liteが未配置です(README「導入」を参照)"

    @staticmethod
    def pages(path, dpi):
        """(ページ数, RGB画像を順に返すジェネレーター)"""
        import numpy as np
        from PIL import Image, ImageOps, ImageSequence
        Image.MAX_IMAGE_PIXELS = 120_000_000
        if path.suffix.lower() == ".pdf":
            import pypdfium2
            try:
                doc = pypdfium2.PdfDocument(str(path))
            except pypdfium2.PdfiumError:
                raise UserError(f"{path.name}: PDFを開けません。パスワード付きか、壊れている可能性があります。")

            def gen():
                try:
                    for i in range(len(doc)):
                        page = doc[i]
                        scale = min(dpi / 72, (60_000_000 / max(page.get_width() * page.get_height(), 1)) ** .5)
                        yield np.array(page.render(scale=scale).to_pil().convert("RGB"))
                finally:
                    doc.close()
            return len(doc), gen()
        try:
            im = Image.open(path)
            n = getattr(im, "n_frames", 1)
        except Exception:
            raise UserError(f"{path.name}: 画像として開けません。")

        def gen():
            with im:
                for fr in ImageSequence.Iterator(im):
                    yield np.array(ImageOps.exif_transpose(fr).convert("RGB"))
        return n, gen()

    def run(self, job, files, opts):
        import numpy as np
        from PIL import Image
        fmts = opts["formats"]
        if not fmts:
            raise UserError("受け取る形式を1つ以上選んでください。")
        dpi, docs, total = int(opts["dpi"]), [], 0
        for f in files:
            try:
                n, gen = self.pages(f, dpi)
                docs.append((f, n, gen))
                total += n
            except UserError as e:
                job.warn(str(e))
        if not docs:
            raise UserError(job.warnings[-1] if job.warnings else "読み取れるファイルがありません。")
        if total > config.MAX_OCR_PAGES:
            raise UserError(f"合計{total}ページあります。1回の上限は{config.MAX_OCR_PAGES}ページなので、分けて出してください。")
        job.progress(0, total, "読み取りの準備")
        eng, done, merged, ntables, nchars = engine(), 0, [], 0, 0
        for f, n, gen in docs:
            stem, results, tables, imgs = f.stem, [], [], []
            try:
                for i, img in enumerate(gen):
                    job.progress(done, total, f"{f.name} {i + 1}/{n}ページ")
                    res, tb = eng.page(img, f"{stem}_{i + 1:04}.png", bool({"xlsx", "csv", "md"} & set(fmts)))
                    results.append(res)
                    tables += [(i + 1, k + 1, g) for k, g in enumerate(tb)]
                    if "pdf" in fmts and f.suffix.lower() != ".pdf":
                        b = io.BytesIO()
                        Image.fromarray(img).save(b, "JPEG", quality=85)
                        imgs.append(b)
                    if not res["text"].strip():
                        job.warn(f"{f.name} {i + 1}ページ: 文字が見つかりませんでした。")
                    hits = [l for l in res["text"].split("\n") if any(p.search(l) for p in SUSPECT)]
                    for l in hits[:5]:
                        job.warn(f"{f.name} {i + 1}ページ: 数字の区切りが不自然です。原本と見比べてください: 「{l[:60]}」")
                    done += 1
            except (OSError, ValueError, Image.DecompressionBombError) as e:
                log_error("ocr入力", e)
                job.warn(f"{f.name}: {len(results) + 1}ページ目から読めませんでした。画像が大きすぎるか、壊れています。このファイルは結果に含めていません。")
                done += n - len(results)
                continue
            job.progress(done, total, f"{f.name} を書き出し中")
            text = "\n\n".join(r["text"] for r in results)
            nchars += len(text)
            ntables += len(tables)
            merged.append(f"【{f.name}】\n{text}")
            if job.preview is None:
                job.preview = dict(kind="text", text=text[:1200], more=len(text) > 1200)
            if "txt" in fmts and not opts["merge"]:
                job.out(stem + ".txt").write_bytes(text.replace("\n", "\r\n").encode("utf-8-sig"))
            if "md" in fmts:
                md = "\n\n".join(r["markdown_text"] for r in results)
                for p, k, g in tables:
                    esc = lambda v: v.replace("|", "\\|").replace("\n", "<br>")
                    md += f"\n\n### 表 {p}ページ {k}\n\n" + "\n".join(
                        "| " + " | ".join(map(esc, r)) + " |" + ("\n|" + " --- |" * len(r) if i == 0 else "") for i, r in enumerate(g))
                job.out(stem + ".md").write_text(md + "\n", encoding="utf-8")
            if "json" in fmts:
                job.out(stem + ".json").write_text(json.dumps(dict(source=f.name, pages=[dict(
                    page=i + 1, width=r["img_width"], height=r["img_height"], lines=[dict(
                        text=l["text"], x=l["boundingBox"][0][0], y=l["boundingBox"][0][1],
                        width=l["boundingBox"][3][0] - l["boundingBox"][0][0], height=l["boundingBox"][3][1] - l["boundingBox"][0][1],
                        vertical=l["isVertical"] == "true") for l in r["json_lines"]]) for i, r in enumerate(results)],
                    tables=[dict(page=p, index=k, rows=g) for p, k, g in tables]), ensure_ascii=False, indent=1), encoding="utf-8")
            if "xml" in fmts:
                job.out(stem + ".xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<OCRDATASET>\n' + "\n".join(r["page_xml"] for r in results)
                                                  + "\n</OCRDATASET>\n", encoding="utf-8")
            if "xlsx" in fmts:
                body = [[i + 1, j + 1, l] for i, r in enumerate(results) for j, l in enumerate(r["text"].split("\n")) if l]
                write_xlsx(job, stem + ".xlsx", [(f"表 p{p}-{k}", None, g) for p, k, g in tables] + [("本文", ["ページ", "行", "テキスト"], body)])
            if "csv" in fmts:
                for p, k, g in tables:
                    write_csv(job, f"{stem}_p{p}_表{k}.csv", None, g)
                if not tables:
                    job.warn(f"{f.name}: 表が見つからなかったため、CSVはありません。")
            if "pdf" in fmts:
                src = f
                if imgs:
                    from reportlab.lib.utils import ImageReader
                    from reportlab.pdfgen import canvas
                    src = job.dir / "img.pdf"
                    cv = canvas.Canvas(str(src))
                    for b, r in zip(imgs, results):
                        k = 595 / min(r["img_width"], r["img_height"])      # 短辺をA4幅に合わせる
                        w, h = r["img_width"] * k, r["img_height"] * k
                        cv.setPageSize((w, h))
                        cv.drawImage(ImageReader(b), 0, 0, w, h)
                        cv.showPage()
                    cv.save()
                try:
                    eng.ocr.embed_text_layer_pdf(str(src), str(job.out(stem + "_検索可.pdf")), results)
                except Exception as e:
                    log_error("pdf埋め込み", e)
                    job.warn(f"{f.name}: このPDFには文字を埋め込めませんでした。ほかの形式で受け取ってください。")
        if "txt" in fmts and opts["merge"] and merged:
            job.out("読み取り結果.txt").write_bytes("\n\n".join(merged).replace("\n", "\r\n").encode("utf-8-sig"))
        job.summary = f"{len(merged)}ファイル、{done}ページから{nchars:,}文字" + (f"、表{ntables}個" if {"xlsx", "csv", "md"} & set(fmts) else "") + "を読み取りました。"
        job.progress(total, total)
