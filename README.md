# AnyCaster

各種のファイル変換サーバーです。ファイルを指定すると、変換して返します。

| 分類 | 変換 | 入力 | 出力 |
|---|---|---|---|
| 読み取り | 画像・PDFの文字読み取り(NDLOCR-Lite) | PDF、JPEG、PNG、TIFFなど | テキスト、検索できるPDF、Excel、表CSV、Markdown、JSON、XML |
| 読み取り | Word・PowerPointの文字を取り出す | docx、docm、pptx、pptm | テキスト、Markdown、表だけExcel、表だけCSV |
| 読み取り | PDFをMarkdownにする | 文字の情報があるPDF | Markdown(見出し、段落、箇条書き、表) |
| 表とデータ | ExcelをきれいなCSVにする | xlsx、xlsm、xls | CSV(シートごと) |
| 表とデータ | 表データの形式を変える | CSV、TSV、JSON、JSON Lines、Excel | Excel、CSV、TSV、JSON、JSON Lines |
| 表とデータ | XMLを表データにまとめる | XML(大量でも可) | Excel、CSV |
| 表とデータ | 固定長ファイルを表にする | 固定長のテキスト(txt、dat など)と、項目名・桁数の定義(CSV、Excel) | Excel、CSV(ヘッダー、データ、フッターごと) |
| 文字 | 文字コードの変換 | テキスト、CSV、XML、HTML、ソースなど | UTF-8、Shift_JIS、JIS、UTF-16、改行の統一 |
| 文字 | 文字と日付の書き方をそろえる | CSV、TSV、テキスト | 入力と同じ形式(全角・半角、空白、和暦・西暦、同じ行の削除) |
| PDF | PDFをまとめる・分ける・変換する(ページの並べ替え、ページ番号も) | PDF、画像 | PDF、PNG、JPEG、テキスト |

どの変換も、ZIPにまとめたファイルを受け付けます。

## 動く環境

| OS | 条件 |
|---|---|
| Windows | 64ビット(x64) |
| Mac | Apple シリコン、macOS 14 以降。Intel の Mac では動きません |
| Linux | x86_64 または arm64。glibc を使うもの(Ubuntu、Debian、RHEL など。Alpine は不可) |

Python のインストールも管理者権限も要りません。

## はじめ方

**1. 取得して展開します。** [Releases](https://github.com/masapico/anycaster/releases) から、最新版のファイルを取得します。

| Windows | Mac / Linux |
|---|---|
| `anycaster-版.zip` を展開 | `tar -xzf anycaster-版.tar.gz` で展開 |

Windows では、展開する前にZIPのプロパティで「許可する」にチェックを入れ、`C:\anycaster` のような短い場所に置いてください。

**2. ネットにつながるPCで、実行環境を作ります。** 使うサーバーと同じ OS、同じ種類の CPU で作ってください。

| Windows | Mac / Linux |
|---|---|
| `setup.bat` を実行 | `./setup.sh` を実行 |

Python、ライブラリ、NDLOCR-Lite をダウンロードし、試験まで済ませて `anycaster-portable` フォルダと、持ち込み用のファイルを作ります。

**3. 起動します。** 同じフォルダの `run.bat`(Mac / Linux は `./run.sh`)を実行し、表示されたアドレスをブラウザで開きます。

閉域のサーバーで使うときは、持ち込み用のファイルを移して展開し、同じように起動します。手順は [docs/operation.md](docs/operation.md) にあります。

## データの扱い

預かったデータは、サーバーに残しません。

- **預けたファイル**は、変換が終わるとすぐに消えます。
- **結果**は、受け取るとすぐに消えます。受け取らなくても30分で消えます(時間は変えられます)。
- **履歴**は残しません。ログにも、ファイル名や中身は残りません。

変換している間と受け取りを待つ間だけ、サーバーの一時フォルダに置きます。電源断などで残ったときは、次の起動時に消えます。詳しくは [運用の「データの扱い」](docs/operation.md#データの扱い) にあります。

## 文書

- [運用](docs/operation.md): 閉域への持ち込み、自動起動、設定、ブラウザの制限、データの扱い
- [バッチから使う](docs/api.md): curl での使い方と、変換ごとの指定
- [開発](docs/development.md): 変換の足し方、試験、リリース

## 知っておくこと

- **OCRは間違えます。** 金額の区切りが不自然な行は知らせますが、数字の取り違えや行の抜けは見つけられません。金額と数量は原本と照合してください。
- 「PDFをMarkdownにする」は、見出し、段落、表を文字の大きさや位置、罫線から推測します。罫線のない表とグラフの中の文字は、並びが崩れることがあります。スキャンしたPDFには「画像・PDFの文字読み取り」を使ってください。
- Excelの見出しは自動で探します。「ExcelをきれいなCSVにする」では、違っていたら「見出しの行」に行番号を入れてください。
- 固定長ファイルの定義で桁数を間違えると、その後の項目がずれます。件数と合計を、フッターの値と見比べてください。定義のひな形は、画面の「使い方とヘルプ」にあります。
- 古い形式の Word と PowerPoint(.doc、.ppt)は読めません。docx や pptx で保存し直してください。
- 1枚のシートに表が2つ以上ある場合は分けられません。先にシートを分けてください。
- **Shift_JISやJISにすると、失われる文字があります。** 異体字、一部の人名の漢字、絵文字などです。受け取る前に、文字と場所の一覧を出します。外字は残りますが、登録したPC以外では違う字に見えることがあります。詳しくは画面の「使い方とヘルプ」にあります。
- 日付は推測で変えません。`01/02/03` のように順が決められないものは、残して知らせます。

## ライセンス

- AnyCaster: [LICENSE](LICENSE)
- 文字の読み取り: NDLOCR-Lite(国立国会図書館、CC BY 4.0)。画面下の出典表示は残してください。同梱のレイアウト認識モデルには [DINOv3 License](https://github.com/facebookresearch/dinov3/blob/main/LICENSE.md) も適用されます。
- 画面: デジタル庁デザインシステム コードスニペット HTML版(2026年12月23日版、MIT License、Copyright (c) 2025 デジタル庁)を加工。全文は `app/static/dads-LICENSE.txt` にあります。
- Python(PSF License)、Mac / Linux 用の Python 配布物(python-build-standalone)、Microsoft Visual C++ ランタイム、各ライブラリの条件は、それぞれの配布元に従います。
