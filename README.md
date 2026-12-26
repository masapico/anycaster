# AnyCaster

データ変換サーバー

| 機能 | 入力 | 出力 |
|---|---|---|
| 文字の読み取り(NDLOCR-Lite) | PDF、JPEG、PNG、TIFFなど | テキスト、検索できるPDF、Excel、表CSV、Markdown、JSON、XML |
| XMLを表に | XML(大量でも可) | Excel、CSV |
| 文字コード | テキスト、CSV、XML、HTML、ソースなど | UTF-8、Shift_JIS、EUC-JP、JIS、UTF-16、改行の統一 |
| ExcelをCSVに | xlsx、xlsm、xls | CSV(シートごと) |


**ネットにつながるPCで**

1. このフォルダを、`C:\anycaster` のような短い場所に置きます。ZIPで受け取ったときは、展開する前にZIPのプロパティで「許可する」にチェックを入れます。
2. `setup.bat` を実行します。Pythonのインストールも管理者権限も要りません。python.org の公式の埋め込み版Python 3.13.17、ライブラリ、NDLOCR-Liteをダウンロードし、試験まで済ませて `anycaster-portable.zip` を作ります。

プロキシが必要なら、コマンドプロンプトで `set HTTPS_PROXY=http://プロキシ:ポート` を実行してから、同じ画面で `setup.bat` を実行します。
接続先は www.python.org、pypi.org、files.pythonhosted.org、codeload.github.com です。

**閉域のサーバーで**

1. `anycaster-portable.zip` を移して、展開します。
2. `run.bat` を実行し、表示されたアドレスをブラウザで開きます。
3. 他のPCから開けないときは、Windowsファイアウォールで8000番(TCP)の受信を社内向けに許可します。

自動で起動するには、タスクスケジューラで「コンピューターの起動時」に `run.bat` を実行するタスクを作ります。「ユーザーがログオンしているかどうかにかかわらず実行する」を選び、「タスクを停止するまでの時間」のチェックを外してください。

## http で使うときのブラウザの制限

Chrome と Edge は、http のサイトから zip、xlsx、pdf などを保存しようとすると止めます。  
利用者は、ブラウザのダウンロード欄で「保存」または「保持」を選べば保存できます。

毎回の操作をなくすには、管理者がこのサーバーだけを許可します(グループポリシー、または次のレジストリ)。

```
reg add "HKLM\SOFTWARE\Policies\Microsoft\Edge\InsecureContentAllowedForUrls" /v 1 /t REG_SZ /d "http://サーバー名:8000"
reg add "HKLM\SOFTWARE\Policies\Google\Chrome\InsecureContentAllowedForUrls" /v 1 /t REG_SZ /d "http://サーバー名:8000"
```

既に別のサイトを `1` に登録しているときは、空いている番号にしてください。
http の通信は暗号化されません。社内の通信を見られる立場の人には内容が読めるため、特に機密性の高いものを扱うなら、IISなどを前に置いて HTTPS にしてください。

## データの扱い

- **ほかの人に見えるのは件数だけです。** 「N件を変換中、N件が待ち」だけを全員に出し、ファイル名、内容、誰のものかは出しません。
- **見分けるのはブラウザ単位です。** ブラウザに持たせた Cookie で見分けます。1台のPCを同じWindowsアカウント、同じブラウザで共有すると、互いに見えます。ブラウザを閉じると結果は受け取れなくなります。
- **預けたファイル**は、変換が終わるとすぐに消えます。
- **結果**は、受け取るとすぐに消えます。受け取らなくても30分で消えます。
- **ログ**にファイル名や中身は残りません。履歴も残しません。
- 停止すると一時フォルダごと消えます。電源断などで残ったときは、次の起動時に消えます。
- 消し方は通常の削除です。ディスクの復元まで防ぐ必要があれば、BitLockerなどでサーバーのディスクを暗号化してください。

## 設定

`run.bat` をメモ帳で開き、該当する行の `rem` を消して値を変えます。

| 名前 | 既定 | 内容 |
|---|---|---|
| PORT | 8000 | 待ち受け番号 |
| ANYCASTER_KEEP_MINUTES | 30 | 受け取られない結果を消すまでの分数 |
| ANYCASTER_MAX_UPLOAD_MB | 300 | 1回の合計サイズ |
| ANYCASTER_MAX_OCR_PAGES | 300 | OCR 1回のページ数 |
| ANYCASTER_MAX_FILES | 10000 | 1回の件数 |
| ANYCASTER_MAX_UNZIP_MB | 1000 | ZIPの展開後サイズ |
| ANYCASTER_MAX_QUEUE | 50 | 待ちの上限 |
| ANYCASTER_WORK | work | 一時フォルダ |

OCRは1件ずつ、ほかの変換は同時に2件まで進みます。

## バッチから使う

Cookieの保存(`-c`)と送信(`-b`)を付けます。付けないと受け取れません。

```
curl -c c.txt -b c.txt http://サーバー名:8000/api/state
curl -c c.txt -b c.txt -F tool=xml -F "options={\"format\":\"csv\"}" -F "files=@注文.zip" http://サーバー名:8000/api/jobs
curl -b c.txt http://サーバー名:8000/api/jobs/受付番号
curl -b c.txt -o 結果.csv http://サーバー名:8000/api/jobs/受付番号/download
curl -b c.txt -X DELETE http://サーバー名:8000/api/jobs/受付番号
```

2行目の応答の `id` が受付番号です。`state` が `done` になったら受け取れます。受け取ったら、最後の行で消してください。使える指定は `/api/tools` に出ます。

## 機能を足す

`app/tools/` に1ファイル置いて再起動すると、画面、待ち行列、受け取りまで自動でつながります。

```python
from ..core import Tool, field, register

@register
class Upper(Tool):
    id, name, short = "upper", "英字を大文字にする", "大文字に"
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

## 知っておくこと

- **OCRは間違えます。** 金額の区切りが不自然な行は知らせますが、数字の取り違えや行の抜けは見つけられません。金額と数量は原本と照合してください。
- Excelの見出しは自動で探します。違っていたら「見出しの行」に行番号を入れてください。
- 1枚のシートに表が2つ以上ある場合は分けられません。先にシートを分けてください。

## ライセンス

- 文字の読み取り: NDLOCR-Lite(国立国会図書館、CC BY 4.0)。画面下の出典表示は残してください。
- 画面: デジタル庁デザインシステム コードスニペット HTML版(2026年12月23日版、MIT License、Copyright (c) 2025 デジタル庁)を加工。全文は `app/static/dads-LICENSE.txt` にあります。
- Python(PSF License)、Microsoft Visual C++ ランタイム、各ライブラリの条件は、それぞれの配布元に従います。
