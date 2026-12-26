# バッチから使う

Cookieの保存(`-c`)と送信(`-b`)を付けます。付けないと受け取れません。

```
curl -c c.txt -b c.txt http://サーバー名:8000/api/state
curl -c c.txt -b c.txt -F tool=xml -F "options={\"format\":\"csv\"}" -F "files=@注文.zip" http://サーバー名:8000/api/jobs
curl -b c.txt http://サーバー名:8000/api/jobs/受付番号
curl -b c.txt -o 結果.csv http://サーバー名:8000/api/jobs/受付番号/download
curl -b c.txt -X DELETE http://サーバー名:8000/api/jobs/受付番号
```

2行目の応答の `id` が受付番号です。`state` が `done` になったら受け取れます。受け取ったら、最後の行で消してください。

サブパスに置いているときは、`http://サーバー名:8000` を `https://サーバー名/anycaster` のように読み替えてください。

- `files` はくり返して、いくつでも付けられます。PDFの結合などは、付けた順に処理します。ZIPの中身は名前の順です(2 は 10 より前)。
- 結果が2つ以上あるときの `download` はZIPです。ファイル名には `xml_2files_20260401_093005.zip` のように、変換が終わった日時(サーバーの時刻)が付きます。1つずつ受け取るには `/api/jobs/受付番号/files/0` のように、`files` の並びの番号を付けます。
- `state` は `waiting`、`running`、`done`、`received`、`error`、`cancelled` のどれかです。`error` のときは `error` に理由が、`warnings` に詳しい理由が入ります。
- 変換先の文字コードにない文字があると、`lost` に入ります(なければ `null`)。`{"encoding": "Shift_JIS", "count": 2, "items": [{"file", "line", "char", "code", "kind", "to"}]}` の形です。`kind` は `異体字`、`外字`、`絵文字`、`そのほか`、`to` は置き換えた後の文字で、変換を止めたときは `null` です。`items` は種類ごとに50件まで、`count` は全部の数です。

- CSVかTSVを作ったときは、`raw` に最初の1つの冒頭(10行まで)が、書き出した文字のまま入ります(なければ `null`)。`{"name", "encoding", "delimiter", "text", "more"}` の形です。`delimiter` は `comma`、`tab`、そのほかの区切り文字そのもの、のどれかです。
- `-F trial=1` を付けると、変換する前の確認になります。「あなたの変換」には出ません。`excel` と、`to` が csv / tsv の `table` で、ZIPではないファイル1件だけに使えます(ほかは 400)。`raw` を見たら `DELETE` で消してください。

「文字コードの変換」のほかは、失われる文字があっても `done` になります。バッチでは `lost` が `null` かを確かめてください。

EUC-JP は指定できません(400 になります)。EUC-JP のファイルは自動で判定して読めます。

`options` の書き方が間違っているときは、受け付けずに 400 を返します。ページ番号や行番号など数字の欄も、ここで確かめます(使わない指定は確かめません)。実際のページ数を超えるなど、ファイルを読まないと分からない間違いは、受け付けた後に `error` になります。

## 変換ごとの指定

`options` に、変えたいものだけをJSONで入れます。最新の一覧は `/api/tools` でも確かめられます。

### `ocr` 画像・PDFの文字読み取り

| 指定 | 内容 | 値(太字が既定) |
|---|---|---|
| `formats` | 受け取る形式 | 配列。**`txt`**、**`pdf`**、`xlsx`、`csv`、`md`、`json`、`xml` |
| `dpi` | PDFの読み取り精細さ | `150`、**`200`**、`300` |
| `merge` | 複数ファイルのテキストを1つにまとめる(formats が txt のとき) | true / **false** |

### `office` Word・PowerPointの文字を取り出す

| 指定 | 内容 | 値(太字が既定) |
|---|---|---|
| `formats` | 受け取る形式(xlsx と csv は表だけ) | 配列。**`txt`**、`md`、`xlsx`、`csv` |
| `notes` | PowerPointの発表者ノートも含める | **true** / false |

### `pdfmd` PDFをMarkdownにする

| 指定 | 内容 | 値(太字が既定) |
|---|---|---|
| `trim` | くり返すヘッダー、フッター、ページ番号を除く | **true** / false |
| `marks` | 元のページ番号を `<!-- 3ページ -->` の形で残す | **true** / false |

### `excel` ExcelをきれいなCSVにする

| 指定 | 内容 | 値(太字が既定) |
|---|---|---|
| `encoding` | CSVの文字コード | **`utf-8-sig`**、`utf-8`、`cp932` |
| `delimiter` | 値の区切り | **`comma`**、`tab`(拡張子は .tsv) |
| `quote` | 値を「"」で囲む | **`minimal`**(必要な値だけ)、`all`(すべて) |
| `header` | 見出しの行 | 文字列(**空欄**) |
| `fill` | 結合セルの値を、結合していた全部のセルに入れる | **true** / false |
| `blank` | 空の行と列を取り除く | **true** / false |
| `trim` | 前後の空白と、セルの中の改行を取り除く | **true** / false |
| `narrow` | 全角の英数字を半角にする | true / **false** |
| `hidden` | 非表示のシート、行、列も含める | **true** / false |

### `table` 表データの形式を変える

| 指定 | 内容 | 値(太字が既定) |
|---|---|---|
| `to` | 変換後の形式 | **`xlsx`**、`csv`、`tsv`、`json`、`jsonl` |
| `encoding` | 文字コード(to が csv / tsv のとき) | **`utf-8-sig`**、`utf-8`、`cp932` |
| `quote` | 値を「"」で囲む(to が csv / tsv のとき) | **`minimal`**(必要な値だけ)、`all`(すべて) |
| `merge` | 複数のファイルを、1つのExcelのシートにまとめる(to が xlsx のとき) | true / **false** |
| `numbers` | 数字を数値にする(to が xlsx / json / jsonl のとき) | true / **false** |
| `header` | 最初の行を見出しとして使う | **true** / false |

### `xml` XMLを表データにまとめる

| 指定 | 内容 | 値(太字が既定) |
|---|---|---|
| `format` | 受け取る形式 | **`xlsx`**、`csv`、`both` |
| `record` | 1行にする要素の名前 | 文字列(**空欄**) |
| `parents` | 親の項目(伝票番号など)を各行につける | **true** / false |
| `repeat` | 行の中でくり返す項目 | **`columns`**、`join` |
| `source` | 元のファイル名の列をつける | **true** / false |
| `numbers` | 数字を数値にする(Excelのみ)(format が xlsx / both のとき) | true / **false** |
| `encoding` | CSVの文字コード(format が csv / both のとき) | **`utf-8-sig`**、`utf-8`、`cp932` |

### `fixed` 固定長ファイルを表にする

固定長ファイル(txt、dat、fix、asc。何件でも)と、定義ファイル(csv、xlsx、xlsm、xls。1件だけ)を、一緒に `files` に付けます。定義の書き方とひな形は、画面の「使い方とヘルプ」にあります。

```
curl -c c.txt -b c.txt -F tool=fixed -F "options={\"to\":\"csv\"}" -F "files=@振込.txt" -F "files=@定義.csv" http://サーバー名:8000/api/jobs
```

| 指定 | 内容 | 値(太字が既定) |
|---|---|---|
| `to` | 受け取る形式(種別ごとに、Excelは1シート、CSVは1ファイル) | **`xlsx`**、`csv` |
| `encoding` | CSVの文字コード(to が csv のとき) | **`utf-8-sig`**、`utf-8`、`cp932` |
| `quote` | 値を「"」で囲む(to が csv のとき) | **`minimal`**(必要な値だけ)、`all`(すべて) |
| `line` | 元の行番号の列をつける | **true** / false |
| `trim` | 項目の後ろの空白を取り除く | **true** / false |
| `from` | 元の文字コード | **`auto`**、`cp932`、`utf-8` |
| `unit` | 桁の数え方 | **`width`**(全角2、半角1)、`chars`(文字数) |

行の長さが定義と違う、どの種別にも当てはまらない、などの問題があっても `done` になります。バッチでは `warnings` が空かを確かめてください。

### `encoding` 文字コードの変換

| 指定 | 内容 | 値(太字が既定) |
|---|---|---|
| `to` | 変換後の文字コード | `utf-8-sig`、**`utf-8`**、`cp932`、`iso2022_jp`、`utf-16` |
| `from` | 元の文字コード | **`auto`**、`utf-8`、`cp932`、`iso2022_jp`、`utf-16` |
| `newline` | 改行 | **`keep`**、`crlf`、`lf` |
| `missing` | 変換先にない文字があったら(to が cp932 / iso2022_jp のとき) | **`stop`**、`geta`、`ref` |
| `declare` | XMLとHTMLの文字コード宣言も書き換える | **true** / false |

### `normalize` 文字と日付の書き方をそろえる

| 指定 | 内容 | 値(太字が既定) |
|---|---|---|
| `width` | 全角の英数字 | **`alnum`**、`all`、`keep` |
| `date` | 日付 | **`keep`**、`iso`、`slash`、`wareki` |
| `columns` | そろえる列の見出し | 文字列(**空欄**) |
| `kana` | 半角カナを全角にする | **true** / false |
| `space` | 前後の空白と、続いた空白を取り除く | **true** / false |
| `dup` | まったく同じ行を1つにする | true / **false** |
| `header` | 最初の行は見出しなので変えない | **true** / false |
| `encoding` | 文字コード | **`keep`**、`utf-8-sig`、`utf-8`、`cp932`、`iso2022_jp`、`utf-16` |

### `pdf` PDFをまとめる・分ける・変換する

| 指定 | 内容 | 値(太字が既定) |
|---|---|---|
| `action` | すること | **`merge`**、`arrange`、`number`、`split`、`extract`、`rotate`、`image`、`frompic`、`text` |
| `order` | ページの並び(action が arrange のとき) | 配列。`[[ファイル, ページ, 回転], ...]` |
| `numbers` | ページ番号を入れる(action が arrange のとき) | `true`、**`false`** |
| `place` | 番号の位置 | `bl`(下の左)、**`bc`**(下の中央)、`br`(下の右)、`tl`、`tc`、`tr`(上) |
| `margin` | 端からの距離(mm) | 文字列(**10**) |
| `style` | 番号の書き方 | **`plain`**(1)、`dash`(- 1 -)、`total`(1 / 10) |
| `fontsize` | 番号の大きさ(ポイント) | `8`、**`10`**、`14` |
| `start` | 最初の番号 | 文字列(**1**) |
| `first` | 何ページ目から入れるか | 文字列(**1**) |
| `every` | 何ページごとに分けるか(action が split のとき) | 文字列(**1**) |
| `pages` | ページ(action が extract / rotate / image のとき) | 文字列(**空欄**) |
| `angle` | 回転(action が rotate のとき) | **`90`**、`180`、`270` |
| `format` | 画像の形式(action が image のとき) | **`png`**、`jpg` |
| `dpi` | 画像の精細さ(action が image のとき) | `96`、**`150`**、`300` |

`place` から `first` までは、action が number のときと、arrange で `numbers` が true のときに使います。

`order` のファイルとページは **0 から**数え、回転は `0`、`90`(右)、`180`、`270`(左)です。書いたページだけが、書いた順に1つのPDFになります。たとえば `[[1, 0, 90], [0, 2, 0]]` は、2件目の1ページ目を右に回したものと、1件目の3ページ目です。ZIPの中身も、名前の順に1件ずつ数えます。
