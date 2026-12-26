# 開発

## 構成

| 場所 | 役割 |
|---|---|
| `serve.py` | 起動。待ち受け番号を先に確保する |
| `app/main.py` | HTTPの受け口 |
| `app/core.py` | 受付の管理、待ち行列、ZIPの展開、後片づけ、変換を登録する仕組み |
| `app/usage.py` | 利用記録(月ごとのCSV) |
| `app/textio.py` | 文字コードの判定と変換、CSVの読み書き、Excelの書き出し |
| `app/pdf.py` | PDFと画像の読み取り、文字の位置と罫線の取り出し、画像からのPDF作成 |
| `app/tools/` | 変換。1ファイルに1つ |
| `app/static/` | 画面。`form.js` が頼む側、`slips.js` が受け取る側、`pages.js` がページの並べ替え、`peek.js` が変換する前の確認(中身を見る、変換後を確かめる)、`help.js` が用語の短い説明、`help.html` がヘルプ(`/help`)。ビルドは不要 |
| `setup.bat`、`setup.sh`、`setup.py` | 実行環境の組み立て |

## 動かす

一度 setup を実行すると、できた環境でこのフォルダのソースを直接動かせます(Mac / Linux の例)。

```
export NDLOCR_DIR=$PWD/anycaster-portable/ndlocr-lite
anycaster-portable/python/bin/python3 serve.py
anycaster-portable/python/bin/python3 tests/test_all.py          # すべて
anycaster-portable/python/bin/python3 tests/test_all.py main new usage # OCR以外(速い)
```

`./run.sh` は `anycaster-portable` の中にコピーされたアプリを動かします。ソースの変更は、`./setup.sh update`(Windows は `setup.bat update`)で反映します。ダウンロードはしません。

## 変換を足す

`app/tools/` に1ファイル置いて再起動すると、画面、待ち行列、受け取りまで自動でつながります。

```python
from ..core import Tool, field, register

@register
class Upper(Tool):
    id, name, short, group = "upper", "英字を大文字にする", "大文字に", "文字"
    summary = "テキストの英字を大文字にします。"
    accept = (".txt",)
    fields = (field("bom", "BOMを付ける", "bool", False),)

    def run(self, job, files, opts):
        for i, f in enumerate(files):
            job.progress(i, len(files), f.name)
            text = f.read_text("utf-8-sig").upper()
            job.out(f.name).write_text(text, "utf-8-sig" if opts["bom"] else "utf-8")
        job.summary = f"{len(files)}件を変換しました。"
```

- `group`: 画面での分類。並びはファイル名の順です(分類は、最初の変換が出てくる順)。
- `queue = "heavy"`: 重い処理に付けると、1件ずつ順番に進みます。
- `field(..., when={"to": ["csv"]})`: ほかの指定がその値のときだけ画面に出します。`advanced=True` は「詳しい設定」にたたみます。どちらも画面だけの働きなので、`run` には常に全部の指定が届きます。
- `when` に辞書のリストを渡すと、どれかに合うときに出します。
- `field(name, label, "pages", [])`: ページの縮小画像を並べて、順番、向き、残すページを決める欄です。1つの変換に1つだけ置けます。値は `[[ファイル, ページ, 回転], ...]` です。
- `hidden = True`: 画面の部品が裏で使う変換に付けます。変換の一覧にも「あなたの変換」にも出ません(例: 縮小画像を作る `pdfpages`、ファイルの冒頭を読む `peek`)。
- `trial = {"to": ["csv"]}`: 変換する前に、1件だけ試して書き出す文字を確かめられるようにします。指定がその値のときだけ使えます。いつでも使えるなら `{}` にします。表示するのは `write_csv()` で最初に書いたものです。
- `queue = "quick"`: 変換する前の確認に使う、すぐ終わる処理の順番待ちです。
- `field(..., notes={"cp932": "注意の文"})`: その値を選んだときに、注意を出します。
- `field(..., "text", "", check="pages")`: 書き方の規則を付けます。規則は `core.py` の `CHECKS` にあり、画面(フォーカスが外れたとき)と受付の両方で確かめます。`run` では `core.tidy()` を通してから読んでください。全角や「〜」をそろえます。`check` を付けた欄は数字の欄とみなし、間違った値を利用記録に残します。
- `field(..., required={"action": ["extract"]})`: その組み合わせのとき、空欄を断ります。
- `topic = "markdown"`、`field(..., topic="encoding")`: 「これは何?」で短い説明を開けるようにします。説明は `help.js` の `TOPICS` に、詳しい説明は `help.html` に書きます。変換を足したら、`help.html` の「やりたいことから選ぶ」にも足してください(試験で確かめています)。
- テキストの書き出しには `textio.encode_file()` か `write_csv()` を使ってください。失われる文字と外字を調べて、画面に知らせます。
- `files` は、利用者が並べた順に届きます。
- 利用者に見せるエラーは `UserError`、続けられる問題は `job.warn()` で知らせます。変換できなかったファイルを飛ばして続けるときは `job.skip(e)` を使います。利用記録に「一部失敗」と原因が残ります。
- `UserError(文, "上限")` や `UserError(文, "入力", "pages")` のように、分類と原因の欄を付けると、利用記録で見分けられます。文面は記録しません。
- それ以外の例外は「想定外のエラー」になり、ログには場所と種類だけが残ります。ファイル名や中身をログに書かないでください。
- **PDFium(pypdfium2)は同時に呼ぶと壊れます。** `app/pdf.py` の `pages()`、`texts()`、`layout()`(文字の位置と罫線)を使ってください。直接呼ぶなら、開いてから閉じるまで `PDFIUM` のロックの中で行います。

## ライブラリの版

`requirements.txt` の `onnxruntime` は、全部のOSで同じ版にしています。NDLOCR-Lite は Mac に 1.23.2 を指定していますが、その版では表のモデル(DeformConv)が動きません。

## リリースする

`v` で始まるタグをプッシュすると、4つの環境で setup を試し、すべて合格したときだけ GitHub のリリースを公開します(`.github/workflows/release.yml`)。

```
git tag v1.0.0
git push origin v1.0.0
```

- 添付するのは、ソースと setup をまとめた ZIP(Windows 用)と tar.gz(Mac / Linux 用)です。Python、ライブラリ、NDLOCR-Lite は、利用者が setup を実行したときにダウンロードします。
- `v1.0.0-rc1` のように `-` を含むタグは、プレリリースになります。
