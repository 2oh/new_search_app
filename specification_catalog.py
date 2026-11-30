"""Published specification workbook snapshot and vehicle-number lookup."""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import unicodedata
import uuid

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from pdf_catalog import connect, digest, operation_lock


SOURCE_NAME = 'ｽﾗｲﾄﾞ仕様一覧.xlsx'
SHEET = '登録詳細一覧'
MANIFEST = 'spec-latest.json'
KIND = 'vehicle-specification'
SCHEMA = '1'
FIELDS = {
    'customer': 'ユーザー名', 'maker': 'メーカー', 'model': '車種', 'model_code': '車型',
    'gvw': 'GVW', 'body_type': '架装種別', 'crane_jack': 'クレーンジャッキ有無',
    'crane_jack_maker': 'クレーンジャッキメーカー', 'deck_width': '荷台幅',
    'headboard_width': '鳥居幅', 'ladder': '鳥居はしご有無',
}
HEADERS = {2: '架装No.', 5: 'ユーザー名', 6: '車両仕様', 7: '車種', 8: '車型',
           9: 'GVW', 10: '種目', 11: '種目', 18: '荷台幅(mm)', 26: '鳥居幅', 27: 'はしご'}
MAKERS = {'日産ﾃﾞｨｰｾﾞﾙ': 'ＵＤ', '三菱ふそう': '扶桑'}
ASCII_FULL = str.maketrans({chr(n): chr(n + 0xFEE0) for n in range(33, 127)} | {' ': '　'})
FULL_ASCII = {ord(value): key for key, value in ASCII_FULL.items()}
HALF_KANA = re.compile(r'[\uff61-\uff9f]+')


def value(cell):
    raw = cell.value
    if isinstance(raw, float) and raw.is_integer():
        return str(int(raw))
    return str(raw).strip() if raw is not None else ''


def full_width(text):
    return HALF_KANA.sub(lambda match: unicodedata.normalize('NFKC', match[0]), text).translate(ASCII_FULL)


def vehicle_number(cell):
    text = value(cell).translate(FULL_ASCII)
    match = re.match(r'[0-9]{4}', text)
    if match:
        return match[0]
    if isinstance(cell.value, (int, float)) and re.fullmatch(r'[0-9]{1,3}', text):
        return text.zfill(4)
    return None


def fill_color(cell):
    fill = cell.fill
    if fill is None or fill.patternType is None:
        return None
    color = fill.fgColor
    return color.type, color.value, color.tint


def row_values(row, row_number, number, warn):
    def validated(column, pattern):
        cell = row[column - 1]
        raw = value(cell)
        normalized = raw.translate(FULL_ASCII)
        if normalized and not re.fullmatch(pattern, normalized):
            warn(f'{get_column_letter(column)}{row_number} / 車番 {number} / 想定外の値 {raw!r}')
            return None
        return normalized or None

    customer, maker, model = (value(row[i]) for i in (4, 5, 6))
    body, crane_flag, crane_maker = (value(row[i]) for i in (9, 10, 11))
    return (full_width(customer) or None, MAKERS.get(maker, maker or None), full_width(model) or None,
            validated(8, r'[a-zA-Z0-9]+'), validated(9, r'[0-9]+'), full_width(body) or None,
            'クレーン' if crane_flag == 'クレーン付' else ('ジャッキ' if crane_maker else 'なし'),
            full_width(crane_maker) or None, validated(18, r'[0-9]+'), validated(26, r'[0-9]+'),
            '有り' if '有' in value(row[26]) else '無し')


def source_records(source, warn):
    book = load_workbook(source, read_only=True, data_only=True)
    try:
        sheet = book[SHEET]
        rows = sheet.iter_rows(min_row=2, max_col=27)
        headers = next(rows, ())
        for column, expected in HEADERS.items():
            if len(headers) < column or value(headers[column - 1]) != expected:
                raise ValueError(f'{get_column_letter(column)}2 の見出しが {expected!r} と一致しません')

        group = None
        seen = set()
        for row_number, row in enumerate(rows, start=3):
            cell = row[1]
            number = vehicle_number(cell)
            color = fill_color(cell)
            if number is None:
                if value(cell):
                    warn(f'B{row_number} / 車番の先頭4桁を取得できません / 元の値 {value(cell)!r}')
                if group is not None:
                    yield group
                    group = None
                continue
            if number in seen:
                raise ValueError(f'B{row_number} / 車番 {number} が重複しています')
            seen.add(number)
            if group is not None and color is not None and color == group[2]:
                last = group[1] or group[0]
                if int(number) != int(last) + 1:
                    raise ValueError(f'B{row_number} / 同色グループの車番が連番ではありません: {last}, {number}')
                group = group[0], number, color, group[3], group[4]
            else:
                if group is not None:
                    yield group
                group = number, None, color, row_number, row_values(row, row_number, number, warn)
        if group is not None:
            yield group
    finally:
        book.close()


def build(source, database, warn=lambda message: None):
    source = Path(source).absolute()
    before = source.stat()
    records = list(source_records(source, warn))
    after = source.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError('読み込み中に仕様Excelが更新されました。再実行してください')
    if not records:
        raise ValueError('有効な車番がありません')
    with connect(database) as db, db:
        db.execute('CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        columns = ', '.join(f'{name} TEXT' for name in FIELDS)
        db.execute(f'CREATE TABLE specifications (first_vehicle TEXT PRIMARY KEY, last_vehicle TEXT, '
                   f'source_row INTEGER NOT NULL, {columns})')
        placeholders = ', '.join('?' for _ in range(3 + len(FIELDS)))
        db.executemany(f'INSERT INTO specifications VALUES ({placeholders})',
                       ((first, last, row, *values) for first, last, _, row, values in records))
        count = sum(int(last or first) - int(first) + 1 for first, last, *_ in records)
        info = dict(kind=KIND, schema=SCHEMA, source=str(source), sheet=SHEET,
                    updated=datetime.now().astimezone().isoformat(timespec='seconds'),
                    count=str(count), groups=str(len(records)))
        db.executemany('INSERT INTO metadata VALUES (?, ?)', info.items())
    return info


def validate(database):
    with connect(database, True) as db:
        info = dict(db.execute('SELECT key, value FROM metadata'))
        if info.get('kind') != KIND or info.get('schema') != SCHEMA:
            raise ValueError('仕様DBの形式に対応していません')
        if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('仕様DBの整合性検証に失敗しました')
        groups, count = db.execute('SELECT COUNT(*), SUM(CAST(COALESCE(last_vehicle, first_vehicle) AS INTEGER) '
                                   '- CAST(first_vehicle AS INTEGER) + 1) FROM specifications').fetchone()
        if not groups or groups != int(info['groups']) or count != int(info['count']):
            raise ValueError('仕様DBの車番数が一致しません')
        datetime.fromisoformat(info['updated'])
    return info


def read_manifest(folder):
    manifest = json.loads((Path(folder) / MANIFEST).read_text(encoding='utf-8-sig'))
    if (not isinstance(manifest, dict)
            or not re.fullmatch(r'spec-catalog-[0-9a-f]{32}\.sqlite', str(manifest.get('file', '')))
            or not re.fullmatch('[0-9a-f]{64}', str(manifest.get('sha256', '')))
            or type(manifest.get('size')) is not int or manifest['size'] <= 0):
        raise ValueError('仕様DBの配信情報が不正です')
    datetime.fromisoformat(manifest['updated'])
    return manifest


def sync(folder, database):
    try:
        manifest = read_manifest(folder)
    except FileNotFoundError:
        return None  # The specification snapshot is optional.
    database = Path(database)
    database.parent.mkdir(parents=True, exist_ok=True)
    with operation_lock(database.with_suffix('.sync.lock')):
        if database.exists() and digest(database) == manifest['sha256']:
            if database.stat().st_size == manifest['size'] and validate(database)['updated'] == manifest['updated']:
                return False
        temporary = database.with_name(f'.spec-sync-{uuid.uuid4().hex}.sqlite')
        try:
            shutil.copyfile(Path(folder) / manifest['file'], temporary)
            if temporary.stat().st_size != manifest['size'] or digest(temporary) != manifest['sha256']:
                raise ValueError('仕様DBの転送検証に失敗しました')
            if validate(temporary)['updated'] != manifest['updated']:
                raise ValueError('仕様DBの更新日時が配信情報と一致しません')
            os.replace(temporary, database)
        finally:
            temporary.unlink(missing_ok=True)
    return True


def options(database, field):
    if field not in FIELDS:
        raise ValueError(f'不明な仕様項目: {field}')
    with connect(database, True) as db:
        return [row[0] for row in db.execute(f'SELECT DISTINCT {field} FROM specifications '
                                            f'WHERE {field} IS NOT NULL ORDER BY {field}')]


def matching_vehicles(database, conditions):
    """OR within a field and AND across fields; return four-character IDs."""
    clauses, args = [], []
    for field, selected in conditions.items():
        if field not in FIELDS:
            raise ValueError(f'不明な仕様項目: {field}')
        if selected:
            placeholders = ', '.join('?' for _ in selected)
            clauses.append(f'{field} IN ({placeholders})')
            args.extend(selected)
    where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
    with connect(database, True) as db:
        rows = db.execute(f'SELECT first_vehicle, last_vehicle FROM specifications{where}', args)
        return {f'{number:04d}' for first, last in rows
                for number in range(int(first), int(last or first) + 1)}
