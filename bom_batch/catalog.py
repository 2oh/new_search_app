"""Local catalog, incremental ingestion and read-only queries."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import unicodedata
import stat
import time
from urllib.parse import quote

import pandas as pd
from openpyxl import load_workbook
from .app_a_compat import detect_header_row, detect_columns, extract_data_from_excel, get_quantity_colors
from .header_detection import find_header

VERSION = 2
EXTRACTION_VERSION = '4'
SCHEMA = '''
CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workbooks(
 id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, folder TEXT NOT NULL,
 name TEXT NOT NULL, mtime INTEGER NOT NULL, size INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sheets(
 id INTEGER PRIMARY KEY, workbook_id INTEGER NOT NULL REFERENCES workbooks(id) ON DELETE CASCADE,
 name TEXT NOT NULL, position INTEGER NOT NULL, header INTEGER NOT NULL,
 UNIQUE(workbook_id,name));
CREATE TABLE IF NOT EXISTS parts(
 id INTEGER PRIMARY KEY, sheet_id INTEGER NOT NULL REFERENCES sheets(id) ON DELETE CASCADE,
 row_number INTEGER NOT NULL, number TEXT, pg TEXT, name TEXT, quantity TEXT,
 color TEXT NOT NULL, color_info TEXT NOT NULL, search_text TEXT NOT NULL,
 material TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS sheet_workbook ON sheets(workbook_id);
CREATE INDEX IF NOT EXISTS part_sheet ON parts(sheet_id);
CREATE INDEX IF NOT EXISTS workbook_time ON workbooks(mtime DESC);
'''


def normalized(value):
    return unicodedata.normalize('NFKC', str(value or '')).casefold()


def stamp(path):
    s = Path(path).stat()
    return s.st_mtime_ns, s.st_size


def clean(value):
    return '' if pd.isna(value) else str(value).strip()


@contextmanager
def connect(path, readonly=False):
    # Escape the native filename, including UNC backslashes. Path.as_uri()
    # puts the server in the authority, which stock SQLite rejects.
    uri = 'file:' + quote(str(Path(path).resolve()), safe='/:') + '?mode=ro' if readonly else None
    db = sqlite3.connect(uri, uri=True) if readonly else sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    try:
        yield db
    finally:
        db.close()


def validate(path):
    with connect(path, True) as db:
        if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('DB整合性エラー')
        version = db.execute("SELECT value FROM metadata WHERE key='version'").fetchone()
        if not version or version[0] != str(VERSION):
            raise ValueError('未対応のDBバージョンです')
        if db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('DB参照整合性エラー')


def extract_book(path, report=lambda msg: None):
    result = []
    detail = getattr(report,'detail',lambda msg: None)
    status = getattr(report,'status',lambda msg: None)
    opened = time.monotonic()
    status(f'Excel読込中: {path.name}')
    detail(f'  Excel読込開始: {path}')
    wb = load_workbook(path, data_only=True)
    detail(f'  Excel読込完了: {time.monotonic()-opened:.2f}秒')
    reader = pd.ExcelFile(wb, engine='openpyxl')
    try:
        for position, ws in enumerate(wb.worksheets):
            started = time.monotonic()
            status(f'{path.name}／シート {position+1}/{len(wb.worksheets)}: {ws.title}')
            detail(f'  シート {position+1}/{len(wb.worksheets)}: {ws.title}')
            detail(f'    使用範囲 {ws.max_row}行 × {ws.max_column}列／結合 {len(ws.merged_cells.ranges)}箇所')
            raw = pd.read_excel(reader, sheet_name=ws.title, header=None)
            if raw.empty:
                continue
            header, columns = find_header(raw)
            if header is None:
                if '重量計算' not in ws.title:
                    report(f'  対象外シート: {ws.title}\n    理由: 品名・数量の見出しを同じ行で検出できません')
                continue
            detail('    検出列: '+', '.join(f'{key}={value+1}列目' for key,value in columns.items()))
            if 'PG名' not in columns:
                detail(f'    PG列未検出: {list(raw.iloc[header].fillna(""))}')
            frame = extract_data_from_excel(reader, ws.title, columns, header)
            colors = get_quantity_colors(path, ws.title, header, columns['数量'], workbook=wb)
            anchors = {}
            for merged in ws.merged_cells.ranges:
                if merged.min_col <= columns['数量'] + 1 <= merged.max_col:
                    for r in range(merged.min_row, merged.max_row + 1):
                        anchors[r] = ws.cell(merged.min_row, merged.min_col)
            rows = []
            previous_number = ''
            for index, row in frame.iterrows():
                excel_row = int(index) + header + 2
                cell = anchors.get(excel_row)
                if cell is None:
                    cell = ws.cell(excel_row, columns['数量'] + 1)
                fg = cell.fill.fgColor
                info = json.dumps({'pattern': cell.fill.patternType, 'type': fg.type,
                                   'value': fg.value, 'tint': fg.tint}, ensure_ascii=False)
                number, pg, name, quantity = [clean(row.get(k, '')) for k in ('品番','PG名','品名','数量')]
                # pandas promotes numeric identifiers to floats when blanks exist.
                # Prefer original cells, preserving text such as 00123 or 123.0.
                if '品番' in columns:
                    value = ws.cell(excel_row, columns['品番']+1).value
                    if value is not None:
                        number = identifier(value)
                    else:
                        number = (previous_number or identifier(row.get('品番',''))) if number else ''
                previous_number = number
                material = clean(row.get('材料', ''))
                color = colors[index] if index < len(colors) else ''
                # NUL boundaries prevent accidental matches spanning two fields.
                searchable = '\0'.join(normalized(v) for v in (str(path), ws.title, number, pg, name, material))
                rows.append((excel_row, number, pg, name, quantity, color, info, searchable, material))
            result.append((ws.title, position, header, rows))
            elapsed = time.monotonic()-started
            detail(f'  シート完了: {ws.title}／{len(rows)}明細／PG名あり {sum(bool(r[2]) for r in rows)}件／{elapsed:.2f}秒')
            if elapsed >= 10:
                report(f'  時間のかかったシート: {ws.title}／{elapsed:.1f}秒')
    finally:
        reader.close()
        wb.close()
    return result


def ingest(root, database, excludes=(), full=False, report=lambda msg: None):
    started = time.monotonic()
    detail = getattr(report,'detail',lambda msg: None)
    root, database = Path(root).resolve(), Path(database).resolve()
    if not root.is_dir():
        raise ValueError(f'検索対象フォルダにアクセスできません: {root}')
    excluded = [Path(p).resolve() for p in excludes if p]
    if any(root.is_relative_to(p) for p in excluded):
        raise ValueError('検索対象ルート全体は除外できません')
    database.parent.mkdir(parents=True, exist_ok=True)
    # Complete enumeration first; any directory error aborts before deletion.
    files, skipped = [], []
    report('対象確認開始：root直下の各フォルダ内だけを確認します（root直下のファイル・孫フォルダは対象外）')
    report('対象外シートのログ（重量計算を含むシート名を除く）を出力します')
    def is_link(path):
        info = path.lstat()
        return path.is_symlink() or bool(getattr(info,'st_file_attributes',0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    for folder in sorted(root.iterdir()):
        if is_link(folder) or not folder.is_dir() or any(folder.resolve().is_relative_to(p) for p in excluded):
            continue
        detail(f'対象確認: {folder.name}')
        for path in sorted(folder.iterdir()):
            if is_link(path) or not path.is_file() or path.name.startswith('~$'):
                continue
            if path.suffix.lower() in ('.xlsx', '.xlsm'):
                files.append(path)
            elif path.suffix.lower() == '.xls':
                skipped.append(str(path))
                detail(f'対象外形式: {path}')
    report(f'対象確認完了：Excel {len(files)}件／xls除外 {len(skipped)}件')
    stats = {'files':len(files), 'updated':0, 'unchanged':0, 'deleted':0,
             'skipped':len(skipped), 'errors':[]}
    with connect(database) as db:
        db.executescript(SCHEMA)
        old_root = db.execute("SELECT value FROM metadata WHERE key='root'").fetchone()
        if old_root and os.path.normcase(old_root[0]) != os.path.normcase(str(root)):
            raise ValueError('既存DBの対象ルートと異なります。別のDBを指定してください')
        known = {r['path']:dict(r) for r in db.execute('SELECT * FROM workbooks')}
        old_version = db.execute("SELECT value FROM metadata WHERE key='version'").fetchone()
        if old_version and int(old_version[0]) > VERSION:
            raise ValueError('このアプリより新しいDBです。更新を中止しました')
        extraction = db.execute("SELECT value FROM metadata WHERE key='extraction_version'").fetchone()
        reindex = bool(old_version and (old_version[0] != str(VERSION) or not extraction or extraction[0] != EXTRACTION_VERSION))
        if reindex:
            report('抽出方式の更新：品番の数値表記などの修正を反映するため、今回だけ全対象を再取込します')
        seen = set()
        # All changes are one transaction: errors leave the last good catalog intact.
        with db:
            db.execute('BEGIN')
            if 'material' not in {r['name'] for r in db.execute('PRAGMA table_info(parts)')}:
                db.execute("ALTER TABLE parts ADD COLUMN material TEXT NOT NULL DEFAULT ''")
            for i, path in enumerate(files, 1):
                key = str(path.relative_to(root))
                seen.add(key)
                try:
                    before = stamp(path)
                    old = known.get(key)
                    if old and not full and not reindex and before == (old['mtime'], old['size']):
                        stats['unchanged'] += 1
                        detail(f'変更なし {i}/{len(files)}: {key}')
                        if i % 100 == 0:
                            report(f'確認 {i}/{len(files)}：変更なし {stats["unchanged"]}件')
                        continue
                    report(f'取込 {i}/{len(files)}: {key}')
                    sheets = extract_book(path, report)
                    if stamp(path) != before:
                        raise RuntimeError('読込中にファイルが変更されました')
                    if old:
                        db.execute('DELETE FROM workbooks WHERE id=?', (old['id'],))
                    wid = db.execute('INSERT INTO workbooks(path,folder,name,mtime,size) VALUES(?,?,?,?,?)',
                                     (key,str(path.parent.relative_to(root)),path.name,*before)).lastrowid
                    for name, position, header, rows in sheets:
                        sid = db.execute('INSERT INTO sheets(workbook_id,name,position,header) VALUES(?,?,?,?)',
                                         (wid,name,position,header)).lastrowid
                        db.executemany('INSERT INTO parts(sheet_id,row_number,number,pg,name,quantity,color,color_info,search_text,material) VALUES(?,?,?,?,?,?,?,?,?,?)',
                                       [(sid,*row) for row in rows])
                    stats['updated'] += 1
                    elapsed = time.monotonic()-started
                    detail(f'完了 {i}/{len(files)} ({i/max(1,len(files)):.0%}) 経過 {elapsed:.0f}秒: {key}')
                except Exception as exc:
                    stats['errors'].append(f'{key}: {exc}')
                    report(f'エラー: {key}: {exc}')
            if stats['errors']:
                raise RuntimeError('取込失敗のため更新を取り消しました。\n' + '\n'.join(stats['errors']))
            for key in known.keys() - seen:
                db.execute('DELETE FROM workbooks WHERE path=?', (key,))
                stats['deleted'] += 1
            for key,value in {'root':str(root), 'version':str(VERSION),
                              'extraction_version':EXTRACTION_VERSION,
                              'updated':datetime.now(timezone.utc).isoformat()}.items():
                db.execute('INSERT OR REPLACE INTO metadata VALUES(?,?)',(key,value))
    validate(database)
    return stats


def metadata(database):
    with connect(database, True) as db:
        return dict(db.execute('SELECT key,value FROM metadata'))


def identifier(value):
    if isinstance(value,(int,float)) and not isinstance(value,bool):
        if pd.isna(value):
            return ''
        if float(value).is_integer():
            return str(int(value))
    return clean(value)
