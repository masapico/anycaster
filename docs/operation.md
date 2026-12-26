# 運用

## 実行環境を作るときの接続先

| OS | 接続先 |
|---|---|
| 共通 | pypi.org、files.pythonhosted.org、codeload.github.com |
| Windows | www.python.org |
| Mac / Linux | github.com、release-assets.githubusercontent.com |

プロキシが必要なら、同じ画面で先に次を実行してから setup を始めます。

- Windows: `set HTTPS_PROXY=http://プロキシ:ポート`
- Mac / Linux: `export HTTPS_PROXY=http://プロキシ:ポート`

## アプリだけを新しくする

アプリのソース(`app`、`docs`、`tests`、`serve.py`)だけが変わったときは、ダウンロードなしで入れ替えられます。

| Windows | Mac / Linux |
|---|---|
| `setup.bat update` | `./setup.sh update` |

- 先に試験をして、合格したときだけ入れ替えます。持ち込み用のファイルも作り直します。
- 起動中のサーバーは、一度止めて起動し直すと新しくなります。
- `run.bat` / `run.sh` は、設定を残すため入れ替えません。その設定は、持ち込み用のファイルにもそのまま入ります。
- Python、ライブラリ、NDLOCR-Lite の版が変わったときは、案内を出して止まります。次のとおり、最初から作り直してください。

最初から作り直すときは、`anycaster-portable` フォルダを消してから実行します。`download` フォルダを残しておくと、ダウンロードを省けます。

## 閉域のサーバーへ持ち込む

| OS | 移すファイル | 展開 | 起動 |
|---|---|---|---|
| Windows | `anycaster-portable.zip` | エクスプローラーで展開 | `run.bat` |
| Mac | `anycaster-portable-mac-arm64.tar.gz` | `tar -xzf ファイル名` | `./run.sh` |
| Linux | `anycaster-portable-linux-x86_64.tar.gz` または `-arm64` | `tar -xzf ファイル名` | `./run.sh` |

Mac で「開発元を確認できない」などと出て起動できないときは、展開したフォルダに付いた検疫の印を外します。自分で作ったファイルだと確かめてから行ってください。

```
xattr -dr com.apple.quarantine anycaster-portable
```

他のPCから開けないときは、サーバーのファイアウォールで8000番(TCP)の受信を許可します。

## 自動で起動する

例の `/opt/anycaster-portable` とユーザー名 `anycaster` は、実際のものに変えてください。

**Windows**: タスクスケジューラで「コンピューターの起動時」に `run.bat` を実行するタスクを作ります。「ユーザーがログオンしているかどうかにかかわらず実行する」を選び、「タスクを停止するまでの時間」のチェックを外してください。

**Linux(systemd)**: `/etc/systemd/system/anycaster.service` を作り、`sudo systemctl enable --now anycaster` を実行します。

```ini
[Unit]
Description=AnyCaster
After=network.target

[Service]
User=anycaster
ExecStart=/opt/anycaster-portable/run.sh
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

**Mac(launchd)**: `/Library/LaunchDaemons/local.anycaster.plist` を作り、`sudo launchctl bootstrap system /Library/LaunchDaemons/local.anycaster.plist` を実行します。

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>local.anycaster</string>
  <key>UserName</key><string>anycaster</string>
  <key>ProgramArguments</key><array><string>/opt/anycaster-portable/run.sh</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
</dict></plist>
```

どちらも、`anycaster` ユーザーがフォルダに書き込めるようにしておきます(一時フォルダと利用記録を作るため)。

## 設定

`run.bat` は該当する行の `rem` を、`run.sh` は行の先頭の `#` を消して値を変えます。行がないものは、同じ形で足してください。

| 名前 | 既定 | 内容 |
|---|---|---|
| PORT | 8000 | 待ち受け番号 |
| HOST | 0.0.0.0 | 待ち受けるアドレス。`127.0.0.1` にすると、そのPCからだけ使えます |
| ANYCASTER_KEEP_MINUTES | 30 | 受け取られない結果を消すまでの分数 |
| ANYCASTER_MAX_UPLOAD_MB | 300 | 1回の合計サイズ |
| ANYCASTER_MAX_OCR_PAGES | 300 | OCRと、PDFを画像にする変換の、1回のページ数 |
| ANYCASTER_MAX_EDIT_PAGES | 500 | ページを見ながら並べ替えるときの、合計のページ数 |
| ANYCASTER_MAX_FILES | 10000 | 1回の件数(ZIPの中身も数えます) |
| ANYCASTER_MAX_UNZIP_MB | 1000 | ZIPの展開後サイズ |
| ANYCASTER_MAX_QUEUE | 50 | 待ちの上限 |
| ANYCASTER_WORK | work | 一時フォルダ |
| ANYCASTER_LOG_MONTHS | 12 | 利用記録を、今月の前に何か月分残すか。`0` にすると記録しません |
| ANYCASTER_LOG_DIR | logs | 利用記録の置き場所 |
| NDLOCR_DIR | ndlocr-lite | NDLOCR-Lite の場所 |

OCRは1件ずつ、ほかの変換は同時に2件まで進みます。

## http で使うときのブラウザの制限

Chrome と Edge は、http のサイトから zip、xlsx、pdf などを保存しようとすると止めます。
利用者は、ブラウザのダウンロード欄で「保存」または「保持」を選べば保存できます。

毎回の操作をなくすには、管理者がこのサーバーだけを許可します。Windows ではグループポリシーか、次のレジストリです。

```
reg add "HKLM\SOFTWARE\Policies\Microsoft\Edge\InsecureContentAllowedForUrls" /v 1 /t REG_SZ /d "http://サーバー名:8000"
reg add "HKLM\SOFTWARE\Policies\Google\Chrome\InsecureContentAllowedForUrls" /v 1 /t REG_SZ /d "http://サーバー名:8000"
```

既に別のサイトを `1` に登録しているときは、空いている番号にしてください。

http の通信は暗号化されません。特に機密性の高いものを扱うなら、次のように IIS や nginx などを前に置いて HTTPS 通信にしてください。

## リバースプロキシの下に置く

`https://サーバー名/anycaster/` のようなサブパスでも使えます。AnyCaster 側の設定は要りません。**プロキシで、サブパスを外してから渡してください。** 次は nginx の例です。

```nginx
location = /anycaster { return 301 /anycaster/; }
location /anycaster/ {
    proxy_pass http://127.0.0.1:8000/;      # 末尾の / で、/anycaster/ を外して渡す
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 300m;
    proxy_read_timeout 300s;
}
```

- **末尾の `/`**: `/anycaster` で開かれたら `/anycaster/` へ転送します。`/` がないと、画面が正しく出ません。
- **`Host`**: 元の値を渡します。渡せないときは `X-Forwarded-Host` に入れます。どちらもないと、送信が「ほかのサイトから」とみなされて断られます。
- **`X-Forwarded-Proto`**: HTTPS のとき、Cookie を HTTPS だけで送るようにするために使います。同じサーバーのプロキシから渡されたときだけ効きます。
- **送信サイズの上限**: `ANYCASTER_MAX_UPLOAD_MB` に合わせます。nginx の既定は1MBなので、変えないと大きなファイルを送れません。
- プロキシを通さずに開かれないようにするには、`HOST` を `127.0.0.1` にします(プロキシが同じサーバーにあるとき)。

## 利用記録

`logs` フォルダに、`usage-2026-12.csv` のような月ごとのCSVを作ります。変換1回、または受け付けられなかった1回が1行です。Excelでそのまま開けます。見られるのは、サーバーのフォルダを開ける人だけです。

| 列 | 内容 |
|---|---|
| 日時 | 変換が終わった時刻、または断った時刻 |
| 利用者 | 匿名の番号。その日に同じブラウザから使われたことだけが分かります |
| 種別 | `変換`、`確認`(中身を見る、変換後を確かめる、縮小画像)、`受付前`(受け付ける前に止めたもの)。利用回数は `変換` で数えます |
| 機能、設定 | 変換の種類(名前は [api.md](api.md))と、選択式の設定 |
| 件数、形式、合計KB | 処理したファイル数(ZIPは中身の数)、送られた形式ごとの数、送られたサイズ |
| 待ち秒、処理秒 | 順番を待った時間と、変換にかかった時間 |
| 結果 | `完了`、`一部失敗`、`エラー`、`取り消し`、`受付不可` |
| 分類 | 原因。`入力`(指定の間違い)、`上限`、`ファイル`(壊れている、パスワード付きなど)、`混雑・容量`、`想定外`(不具合の疑い)、`そのほか` |
| 欄、入力値 | 原因になった設定の名前と、入れられた値 |
| 場所 | プログラムの場所か、断ったときの番号。`画面` は、送信する前にブラウザが止めたものです |
| 注意の件数 | 画面に出した注意の数 |

- **残さないもの**: ファイル名、中身、エラーの文面、IPアドレス、Cookie。
- **入力値**: ページ番号などの数字の欄だけ、`「1-3」` のように残します。列の見出しなどの文字の欄と、電話番号や日付かもしれない値は、`4字(漢字)` のように字数と種類だけを残します。
- **利用者の番号**は毎日変わります。サーバーを再起動したときと、利用者がブラウザを閉じたときも変わるので、人数は多めに出ます。
- 一部失敗したときは、最初の1件の原因だけを書きます。
- **Windows では、Excelで開いている間は書き込めません。** その間の記録は1,000行までメモリに置き、閉じた後に書きます。長く見るときは、コピーを開いてください。
- 記録しないようにするには、`ANYCASTER_LOG_MONTHS` を `0` にします。それまでの記録は消えないので、要らなければ `logs` フォルダを消してください。
- 持ち込み用のファイルには入りません。サーバーを新しいフォルダに入れ替えるときは、`logs` フォルダを移してください。

## データの扱い

- **ほかの人に見えるのは件数だけです。** 「N件を変換中、N件が待ち」だけを全員に出し、ファイル名、内容、誰のものかは出しません。
- **見分けるのはブラウザ単位です。** ブラウザに持たせた Cookie で見分けます。1台のPCを同じアカウント、同じブラウザで共有すると、互いに見えます。ブラウザを閉じると結果は受け取れなくなります。
- **預けたファイル**は、変換が終わるとすぐに消えます。
- **結果**は、受け取るとすぐに消えます。受け取らなくても30分で消えます。
- **ページを見ながら並べ替えるとき**は、縮小画像を作るときと変換するときの2回、ファイルを送ります。1回目に預けたファイルは縮小画像ができると、縮小画像はブラウザに届くと、すぐに消えます。
- **中身を見るときと、変換後を先に確かめるとき**も、変換とは別にファイルを1件送ります。大きなCSVの中身を見るときは、先頭の256KBだけを送ります。預けたファイルと結果は、画面に表示するとすぐに消えます。
- **利用記録とログ**に、ファイル名や中身は残りません。残すものは「[利用記録](#利用記録)」にあります。
- **利用者のブラウザ**には、選択式の設定と画面の色だけが残ります。ファイル名と、列名やページ番号など自由に書く欄の内容は残しません。
- **開いているページ**は、「設定を変えてもう一度」のために、送ったファイルと設定をメモリの中で覚えています。控えを消すか、ページを閉じるか読み込み直すと忘れます。サーバーや端末のディスクには残しません。
- 停止すると一時フォルダごと消えます。電源断などで残ったときは、次の起動時に消えます。
- 消し方は通常の削除です。ディスクの復元まで防ぐ必要があれば、BitLocker、FileVault、LUKS などでサーバーのディスクを暗号化してください。
