# WindowsのDB更新バッチをまとめて運用する

アプリAのPDF索引、構成部品表DB、仕様DBをWindowsの更新端末で作成し、アプリAの「検索データ配信元フォルダ」に公開します。更新端末でPythonやExcelのインストールは不要です。

## 1．更新用端末に配置する

ビルド済みの `dist/db_update` の中身を、例えば `C:\Search DB Update` にコピーします。`db_update_config.example.json` を `db_update_config.json` に複製し、配置先でUTF-8のまま編集します。まとめ実行・個別実行ともにこの設定を使います。

| 更新対象 | EXE | 統合JSONがない場合の設定名 | 個別実行用CMD | 公開先の目印 |
| --- | --- | --- | --- | --- |
| PDF索引 | `pdf_index_update.exe` | `pdf_index_config.json` | `daily_pdf_index.cmd` / `manual_pdf_index.cmd` | `pdf-latest.json` |
| 構成部品表 | `parts_name_ingest_v0.1.4.exe` | `batch_config.json` | `daily_bom.cmd` / `manual_bom.cmd` | `latest.json` と `ASSY名一覧.xlsx` |
| 車両仕様 | `specification_update.exe` | `specification_config.json` | `daily_specification.cmd` / `manual_specification.cmd` | `spec-latest.json` |

新しいCMDは同じフォルダに `db_update_config.json` があれば優先します。設定内容のエラーは終了コード `1` になります。このファイルがなければ表の個別JSONを使います。EXEを直接実行する場合は、従来どおり `--config` で使うJSONを指定できます。

### 既存設定から移行する

旧JSONを控え、値を次のように写します。

| 旧設定 | `db_update_config.json` の項目 | 指定する場所 |
| --- | --- | --- |
| 3ファイルの `publish` | `publish` | アプリAで参照中の共通配信フォルダ。旧配信先が異なる場合は、切替先を決めてから実行します。 |
| 3ファイルの `logs` | `logs` | 更新端末上の共通ログフォルダ。ファイル名の先頭は `pdf-index-`、`batch-`、`specification-` です。 |
| `pdf_index_config.json` の `root` と `database` | `pdf_index.root` と `pdf_index.database` | PDF親フォルダとPDF索引の作業DB。 |
| `batch_config.json` の `root` と `database` | `bom.root` と `bom.database` | 構成部品表の親フォルダと既存作業DB。同じ作業DBを指せば差分更新を引き継ぎます。 |
| `batch_config.json` の `exclude` | `bom.exclude` | 除外フォルダの配列。除外先がなければ `[]` とします。 |
| `specification_config.json` の `root` | `specification.root` | `ｽﾗｲﾄﾞ仕様一覧.xlsx` のあるフォルダ。 |
| 新規項目 | `specification.database` | 更新端末上の仕様DB専用ファイル。例は `storage/specification.sqlite`。処理のたびに全件再作成し、正常に公開できた版の作業DBをここに保存します。旧設定形式で `database` を省略した場合は一時フォルダを使います。 |

- 相対パスは `root`、`database`、`publish`、`logs`、`exclude` のどれも、設定JSONのあるフォルダが基準です。同じ場所にJSONを置く場合や、元データ等も同じ相対位置へ移す場合は相対パスを使えます。
- JSONの場所だけを変えて同じ実体を参照する場合は、旧JSONの基準位置から実パスを確認し、絶対パスに書き換えます。例えば旧JSONが `C:\PartsNameSearch` にあり、`"database": "storage/index.sqlite"` だった場合、新JSONの `bom.database` は `"C:/PartsNameSearch/storage/index.sqlite"` とします。
- 共有フォルダのJSON表記例は `"//FILESERVER/共有/検索データ配信"` です。除外する共有フォルダは、例えば `"exclude": ["//FILESERVER/共有/構成部品表/旧版"]` とします。旧JSONの `"exclude": ["../保管/旧版"]` を移す場合も、旧JSONを基準に実パスを確認します。
- 3つの `database` は別々のローカル作業ファイルを指定します。更新を実行するWindowsアカウントに、元データの読み取り、共有配信先の読み書きと期限切れDBの削除、作業DBとログの読み書き権限が必要です。アプリを使うアカウントには共有配信先の読み取り権限が必要です。

PDFと仕様の入力の詳細は [PDF索引の手順](PDF_INDEX_SETUP.md) と [仕様DBの手順](SPECIFICATION_SETUP.md) を参照してください。

### 構成部品表のASSY名

`publish` に指定した配信先直下の `assy_name_map.csv` を使います。同じ配信先なら既存のCSVをそのまま使えます。配信先を変える場合はCSVも新配信先の直下へコピーします。UTF-8（BOM付き可）で、見出しは `元シート名,統一ASSY名` です。例えば元Excelのシート名 `組立` を `台枠` と表示するには、見出しの下に `組立,台枠` と記入します。元シート名は `ASSY名一覧.xlsx` の「元シート名」と完全一致で指定します。統一ASSY名が空欄の場合や、対応表に登録していない元シート名は元のままです。

構成部品表の公開DBだけに対応表を反映し、元Excelと作業DBのシート名を保持します。対応表の形式不正や元シート名の重複はログに記録し、前回公開を維持します。一覧をExcelで開いたまま上書きできない場合はログに記録されます。この場合もDBの公開は完了します。

## 2．手動実行と確認

1. 検証用の元データ・作業DB・ログ先と、3つに共通する検証用配信先を設定します。
2. `manual_db_update.cmd` をダブルクリックします。PDF索引、構成部品表、仕様の順で実行し、途中で失敗したDBがあっても残りの処理に進みます。最後に3本の個別終了コードを表示して停止します。
3. 各終了コードが `0` であり、3種の `*-latest.json`（構成部品表は `latest.json`）と、そこから参照されるSQLiteが同じ配信先にあることを確認します。構成部品表は `ASSY名一覧.xlsx` も確認します。
4. 検証用のアプリAで「検索データ配信元フォルダ」にそのフォルダを指定し、「最新データ取得」で3種の更新日時を確認します。複合で構成部品表と仕様を使えることも確認します。

PowerShellから実行する場合は、処理後の停止がない `daily_db_update.cmd` を使えます。

```powershell
& 'C:\Search DB Update\daily_db_update.cmd'
$LASTEXITCODE
```

まとめ実行の終了コードは、全件成功なら `0`、失敗があれば最初に失敗した処理の終了コードです。起動ファイル・設定がない場合は `2`、各バッチの通常の処理例外は `1` です。失敗した処理のログを確認し、原因を解消してから対応する個別CMDで再実行できます。PDF、構成部品表、仕様はそれぞれ独立した公開です。処理に失敗したDBの前回公開は維持され、成功したDBは新しい版になります。

## 3．タスクスケジューラへ切り替える

1. 既存の更新タスクの名前・設定・実行結果を記録し、稼働中のタスクが終了したことを確認します。同じ配信先の同じDBに対する旧タスクを無効にしてから、まとめ実行のタスクを有効にします。個別CMDと旧EXEは障害調査・切戻しに使えます。
2. 「タスクの作成」で更新用アカウントを指定します。自端末では「ユーザーがログオンしているときのみ実行する」とし、トリガーは自分のログオン時から数分後にします。常設端末では共有先へアクセスできるアカウントとタスク実行設定を確認の上、「毎日」の時刻を指定します。
3. 操作のプログラムは `C:\Windows\System32\cmd.exe`、引数は `/d /c ""C:\Search DB Update\daily_db_update.cmd""`、開始は `C:\Search DB Update`（引用符なし）です。実際のローカル配置先に読み替えます。
4. 「既に実行中の場合」は「新しいインスタンスを開始しない」、必要に応じて「タスクを要求時に実行する」を有効にします。強制停止の時間上限は3処理の合計実測時間を見て設定します。まとめ実行中の個別実行や旧版との並行実行は避けます。
5. 登録したタスクを右クリックして「実行」し、終了後に「前回の実行結果」 `0x0`、3本のログ、各公開情報を確認します。 `0x41301` は処理中です。ログオン時設定ではサインインし直して遅延起動も確認します。

切り戻す場合は新しいタスクを無効にし、実行が終わってから旧タスクを有効にします。各処理が指す既存の設定と公開先を照合してから実行してください。

## 公開DBの保持

各DBの公開に成功した際、同じDBの公開用SQLiteのうち更新時刻が240時間より前のファイルを整理します。今回の公開版と直前に公開されていた版は経過時間に関わらず保持します。直前の公開情報を確認できない場合は、その回の整理を見送ります。対象はバッチの命名規則に一致した公開SQLiteです。元Excel、作業DB、設定、ASSY名対応表、他の種類のDBは整理対象外です。整理でエラーが出たときはログを確認してください。公開に成功していれば、整理のエラーだけで公開を取り消すことはありません。

## ログオン時の遅延を分単位で指定する

画面の選択肢に必要な時間がない場合は、同梱の `tools/set_task_delay.ps1` を使えます。更新用フォルダでPowerShellを開き、実際のタスク名を指定します。

```powershell
& .\tools\set_task_delay.ps1 -TaskName '検索DB更新' -Minutes 3
& .\tools\set_task_delay.ps1 -TaskName '検索DB更新' -Minutes 3 -Apply
```

最初のコマンドで `Number / Type / Delay` を確認してから2行目を実行します。ログオン時なら `LogonTrigger` です。対象トリガーが2番目なら `-TriggerNumber 2`、タスクが別フォルダにあれば `-TaskPath '\そのフォルダ\'` を付けます。変更前のXMLは `work/task-backups/` に保存されます。適用後に `Verified: PT3M` 等と表示されることを確認します。

### v1.4.37の構成部品表バッチへ更新するとき

配信端末の構成部品表バッチEXEを更新して、従来の設定で通常の差分更新を実行します。初回は既存の作業DBの抽出方式を検出し、変更のないExcelも含めて品名を再作成するため、全件取込に相当する時間が掛かります。次回から通常の差分更新に戻ります。クライアントで「最新データ取得」を押すと、新しい品名で全体検索できます。
