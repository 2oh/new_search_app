# 仕様Excel①のDB作成バッチ

v1.4.35以降の統合設定は [DB更新タスクの手順](DB_TASK_SETUP.md) を参照してください。統合JSONの `specification` に `root` と `database` を設定します。以下は仕様DBを個別に配備し、従来のJSONを使う場合の手順です。

## テスト環境で準備する

1. バッチ用フォルダに `specification_update.exe`、`manual_specification.cmd`、`daily_specification.cmd`、`specification_config.example.json` を置きます。
2. 設定例をコピーし、コピーの名前を `specification_config.json` にします。メモ帳で開き、次の場所を設定してUTF-8のまま保存します。パスは `/` 区切りで入力できます。共有フォルダの例は `//server/share/folder` です。
   - `root` は `ｽﾗｲﾄﾞ仕様一覧.xlsx` が入っているフォルダです。ファイル名は設定に含めません。現地では構成部品表の種別フォルダが並ぶ親フォルダを指定できます。構成部品表バッチはこの親フォルダ直下のファイルを走査対象に含めません。
   - `publish` は仕様DBの出力先です。初回はテスト用の出力先を指定します。
   - `logs` はログの保存先です。`logs` と書くと設定ファイルと同じ場所に `logs` フォルダを作ります。
   - `database` は作業DBの保存先です。例えば `storage/specification.sqlite` とすると、JSONの位置を基準に保存します。この項目を省略するとWindowsの一時フォルダを使います。
3. 入力ファイルの「登録詳細一覧」シートに、実データが3行目から入っていることを確認します。B列の車番で1行1台として取り込み、セルの色は参照しません。

## 実行して確認する

バッチ用フォルダで `manual_specification.cmd` をダブルクリックします。処理後も画面が残るので、終了コードを確認してから任意のキーを押して閉じます。`daily_specification.cmd` は同じ処理を終了時に停止せず実行する日次タスク用です。PowerShellから直接実行する場合は次の2行を順に実行します。

```powershell
& .\specification_update.exe --config .\specification_config.json
$LASTEXITCODE
```

終了コード `0` と「公開完了」、車番の件数を確認します。`publish` には `spec-latest.json` と、それが指す `spec-catalog-*.sqlite` が作られます。

統合JSONで個別実行するときは、CMDをそのまま使うか、EXEの `--config` に `db_update_config.json` を指定します。仕様DBは毎回全件を作り直します。作成・公開が成功した版を作業DBに保存し、失敗時は前回の作業DBと公開版を維持します。

公開時に警告件数を表示します。警告がある場合は `logs` の `specification-YYYYMMDD.log` で、対象シート・セル、車番、項目名、元の値を確認できます。想定外の値はその項目を未設定にし、車番を読めない行は取り込まずに次の行へ進みます。空欄行や車番の欠番はスキップします。同じ4桁の車番が複数箇所にある場合は、行番号を示して終了コード `1` で終了し、前回公開を保持します。

## テスト配信からアプリで取得する

本番の配信フォルダと別に、例えば `C:/test/specification-publish` を作り、テスト用 `specification_config.json` の `publish` に指定します。バッチの公開確認だけなら、ここに仕様DBが出力された時点で確認できます。

アプリまで確認する場合は、本番配信先からPDF索引の `pdf-latest.json` とそれが指すSQLiteファイル、構成部品表の `latest.json` とそれが指すSQLiteファイルを、テスト用フォルダへコピーします。テスト用のv1.4.20で「設定」→「検索データ配信元フォルダ」にそのフォルダを指定し、「最新データ取得」を実行します。複合モードの参照データで車両仕様が取得済みになることを確認します。

v1.4.20は旧形式・新形式の両方に対応しています。v1.4.19が新形式の仕様DBを参照すると取得時に形式エラーになるため、運用中の配信先への公開はクライアントの切替後に行います。検索操作は [複合検索の手順](COMPOSITE_SETUP.md#車両仕様で絞り込む) を参照してください。

## 開発環境でのビルド・単体テスト

作業コピーのルートで次を実行します。EXEは `dist/specification` に出力されます。

```powershell
& 'C:\dev\new_search_app_build_v112\Scripts\python.exe' -B -m PyInstaller --noconfirm --onefile --console --name specification_update --distpath dist/specification --workpath build/specification --specpath build/specification --paths . specification_batch.py
& 'C:\dev\new_search_app\Scripts\python.exe' -B -m unittest discover -s tests -p test_specification.py -v
```
