# 仕様Excel①のDB作成バッチ

## テスト環境で準備する

1. バッチ用フォルダに `specification_update.exe` と `specification_config.example.json` を置きます。
2. 設定例をコピーし、コピーの名前を `specification_config.json` にします。メモ帳で開き、次の場所を設定してUTF-8のまま保存します。パスは `/` 区切りで入力できます。共有フォルダの例は `//server/share/folder` です。
   - `root` は `ｽﾗｲﾄﾞ仕様一覧.xlsx` が入っているフォルダです。ファイル名は設定に含めません。現地では構成部品表の種別フォルダが並ぶ親フォルダを指定できます。構成部品表バッチはこの親フォルダ直下のファイルを走査対象に含めません。
   - `publish` は仕様DBの出力先です。初回はテスト用の出力先を指定します。
   - `logs` はログの保存先です。`logs` と書くと設定ファイルと同じ場所に `logs` フォルダを作ります。
3. 入力ファイルの「登録詳細一覧」シートに、実データが3行目から入っていることを確認します。列の採否を記した参考版のExcelは確認資料として使います。

## 実行して確認する

バッチ用フォルダでPowerShellを開き、次の2行を順に実行します。

```powershell
& .\specification_update.exe --config .\specification_config.json
$LASTEXITCODE
```

終了コード `0` と「公開完了」の表示を確認します。`publish` には `spec-latest.json` と、それが指す `spec-catalog-*.sqlite` が作られます。ログの「車番」は対象となる台数、「仕様」は同色グループや単独行をそれぞれ1件とした数です。

「想定外の値」が出たセルは仕様DBで未設定になります。同じ色が連続する範囲の車番に欠落があったり、同じ車番が複数箇所に出たりすると、行番号を示して終了コード `1` で終了します。前回公開済みの `spec-latest.json` は保持します。ログは `logs` の `specification-YYYYMMDD.log` で確認できます。

アプリA v1.4.19では、同じ配信先に3種類のDBを置き、「最新データ取得」を押すと仕様DBも取得できます。検索操作は [複合検索の手順](COMPOSITE_SETUP.md#車両仕様で絞り込む) を参照してください。

## 開発環境でのビルド・単体テスト

作業コピーのルートで次を実行します。EXEは `dist/specification` に出力されます。

```powershell
& 'C:\dev\new_search_app_build_v112\Scripts\python.exe' -B -m PyInstaller --noconfirm --onefile --console --name specification_update --distpath dist/specification --workpath build/specification --specpath build/specification --paths . specification_batch.py
& 'C:\dev\new_search_app\Scripts\python.exe' -B -m unittest discover -s tests -p test_specification.py -v
```
