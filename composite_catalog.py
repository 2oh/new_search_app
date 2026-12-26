"""Read App C snapshots without importing or modifying the running App C."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import re
import shutil
import unicodedata
import uuid

from normal_search import SearchLimitExceeded, SearchTerms, fold_search_kana, parse_search_query, path_key
from part_rules import (DEFAULT_RULES, FULLWIDTH_ALNUM, compact_material, display_material,
                        eligible, fullwidth_part_name, normalize_identifier, part_key, pdf_keyword)
from pdf_catalog import connect, digest, operation_lock


DRAWING_NUMBER = re.compile(r'(?<!\d)[0-9]{7,8}(?!\d)')
VEHICLE_PREFIX = re.compile(r'([0-9]{4})(?![0-9])')


def normalized(value):
    return unicodedata.normalize('NFKC', str(value or '')).casefold()


def display_bom_folder(folder):
    components = re.split(r'([/\\])', folder)
    if normalized(components[0]) == 'ヒップダウン(テールスロープ)':
        components[0] = 'テールスロープ'
    components[::2] = [fullwidth_part_name(name) if name != '.' else name for name in components[::2]]
    return ''.join(components)


def drawing_numbers(value):
    return DRAWING_NUMBER.findall(value.translate(FULLWIDTH_ALNUM))


def search_aliases(row, pg, number, source_material, compact, material):
    # Keep the searchable aliases in the same order as the fields shown in match details.
    label = 'PG名' if pg == row['pg'] else 'PG名（引き継ぎ・空白整理後）'
    yield label, pg
    if row['resolved_pg'] != pg:
        yield 'PG名（整形後）', row['resolved_pg']
    if number and number != row['number']:
        yield '品番（整形後）', number
    for alias in dict.fromkeys((compact, material)):
        if alias and alias != source_material:
            yield '材料（整形後）', alias
    if row['assy'] != row['sheet']:
        yield '表示ASSY', row['assy']


def prepare_pdf_search(paths, *, contains='', excludes='', progress=None):
    """Collect PDF candidates and index query matches by drawing number."""
    includes, excludes = parse_search_query(contains), parse_search_query(excludes)
    if not includes and not excludes:
        return paths, {}
    included_terms, excluded_terms = SearchTerms(includes), SearchTerms(excludes)
    candidates = []
    pdfs_by_number = defaultdict(list)
    total = len(paths)
    for index, path in enumerate(paths, 1):
        if progress and (index == 1 or index % 500 == 0 or index == total):
            progress((f'PDFファイル名の検索：{index}/{total}件', index / total))
        stem = Path(path).stem
        text = fold_search_kana(normalized(stem))
        if excluded_terms.matches_any(text):
            continue
        candidates.append(path)
        if includes and included_terms.matches_all(text):
            for number in dict.fromkeys(drawing_numbers(stem)):
                pdfs_by_number[number].append(str(path))
    return candidates, pdfs_by_number


def _read_metadata(db):
    info = dict(db.execute('SELECT key,value FROM metadata'))
    if info.get('version') != '2':
        raise ValueError('未対応の構成部品表DBです')
    return info


def metadata(path):
    with connect(path, True) as db:
        return _read_metadata(db)


def imported_vehicle_ids(path):
    with connect(path, True) as db:
        _read_metadata(db)
        return {match[1] for name, in db.execute('SELECT DISTINCT name FROM workbooks')
                if (match := VEHICLE_PREFIX.match(name))}


def read_assy_aliases(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='assy_aliases'").fetchone():
        return {}
    aliases = {}
    for original, display in db.execute('SELECT original_name,display_name FROM assy_aliases'):
        if (not isinstance(original, str) or not original.strip() or original in aliases
                or not isinstance(display, str) or not display.strip()):
            raise ValueError('ASSY名対応表の内容が不正です')
        aliases[original] = display
    return aliases


def load_assy_aliases(database):
    if not Path(database).is_file():
        return {}
    with connect(database, True) as db:
        return read_assy_aliases(db)


@dataclass(frozen=True)
class FilterChoices:
    folders: set[str]
    sheets: set[str]
    assy_aliases: dict[str, str]


def load_filter_choices(database):
    with connect(database, True) as db:
        _read_metadata(db)
        aliases = read_assy_aliases(db)
        # As with Catalog, include sheets that have any imported part row.
        # The part eligibility rules are applied during search.
        rows = list(db.execute('''
            SELECT DISTINCT w.folder, s.name
            FROM sheets s JOIN workbooks w ON w.id=s.workbook_id
            WHERE s.id IN (SELECT DISTINCT sheet_id FROM parts)'''))
    return FilterChoices({folder for folder, _ in rows},
                         {aliases.get(sheet, sheet) for _, sheet in rows}, aliases)


def validate(path):
    info = metadata(path)
    if not Path(info.get('root', '')).is_absolute():
        raise ValueError('構成部品表DBのルートが不正です')
    datetime.fromisoformat(info['updated'])
    with connect(path, True) as db:
        if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok' or db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('構成部品表DBの整合性エラー')
        db.execute('SELECT material,search_text FROM parts LIMIT 0')
        read_assy_aliases(db)
        for row in db.execute('SELECT path FROM workbooks'):
            relative = Path(row[0])
            if relative.is_absolute() or relative.drive or '..' in relative.parts or not row[0]:
                raise ValueError(f'構成部品表DBのパスが不正です：{row[0]}')
    return info


def sync(folder, database):
    folder, database = Path(folder), Path(database)
    manifest = json.loads((folder / 'latest.json').read_text(encoding='utf-8-sig'))
    name = manifest.get('file', '')
    if not isinstance(name, str) or not re.fullmatch(r'catalog-[0-9a-f]{32}\.sqlite', name):
        raise ValueError('構成部品表DBの公開ファイル名が不正です')
    if (not isinstance(manifest.get('sha256'), str) or not re.fullmatch('[0-9a-f]{64}', manifest['sha256'])
            or type(manifest.get('size')) is not int or manifest['size'] <= 0):
        raise ValueError('構成部品表DBの公開情報が不正です')
    database.parent.mkdir(parents=True, exist_ok=True)
    with operation_lock(database.with_suffix('.sync.lock')):
        if database.exists() and digest(database) == manifest['sha256']:
            validate(database)
            return False
        temporary = database.with_name(f'.bom-sync-{uuid.uuid4().hex}.sqlite')
        try:
            shutil.copyfile(folder / name, temporary)
            if temporary.stat().st_size != manifest['size'] or digest(temporary) != manifest['sha256']:
                raise ValueError('構成部品表DBの転送検証に失敗しました')
            if validate(temporary)['updated'] != manifest.get('updated'):
                raise ValueError('構成部品表DBの更新日時が一致しません')
            os.replace(temporary, database)
            return True
        finally:
            temporary.unlink(missing_ok=True)


def date_bound(value, end=False):
    if not value.strip():
        return None
    try:
        day = date.fromisoformat(value.strip())
        if end:
            day += timedelta(days=1)
        return int(datetime.combine(day, datetime.min.time()).timestamp() * 1_000_000_000)
    except (ValueError, OverflowError) as exc:
        raise ValueError('元Excel更新日は YYYY-MM-DD で入力してください') from exc


class PartSearchEvidence:
    """Capture source rows and PDF-number links for a single part search."""

    def __init__(self, root, contains, excludes, pdf_names, *, workbook_names=False):
        self.root = Path(root)
        self.contains, self.excludes, self.pdf_names = contains, excludes, pdf_names
        self.workbook_names = workbook_names
        self.pdf_available = False
        self.rows = defaultdict(list)
        self.pdfs_by_number = {}

    def add(self, row, numbers, pdfs_by_number):
        numbers = tuple(dict.fromkeys(numbers))
        self.rows[row['key']].append((row, numbers))
        for number in numbers:
            self.pdfs_by_number.setdefault(number, pdfs_by_number[number])

    def detail(self, key, index):
        row, numbers = self.rows[key][index]
        terms = list(dict.fromkeys(parse_search_query(self.contains)))
        path = str(self.root / row['path'])
        source_material = row['source_material']
        fields = [('元シート名', row['sheet']), ('品番', row['number']),
                  ('PG名', row['pg']), ('元品名', row['source_name']), ('材料', source_material)]
        aliases = list(search_aliases(row, row['source_pg'], normalize_identifier(row['number']),
                                     source_material, compact_material(source_material), row['material']))
        indexed = row['search_text'].split('\0')
        base_count = len(indexed) - len(aliases)
        if base_count != len(fields):
            fields = [('構成部品表の検索用索引', value) for value in indexed[:base_count]]
        fields += aliases
        text = row['search_text']
        if self.workbook_names:
            fields.append(('構成部品表ファイル名', row['workbook_stem']))
            text += '\0' + row['workbook_search']
            indexed.append(row['workbook_search'])
        matches = []
        bom_match = SearchTerms(terms).matches_all(text)
        if bom_match:
            for term in terms:
                term_match = SearchTerms((term,))
                for (label, value), field_text in zip(fields, indexed):
                    if term_match.matches_all(field_text):
                        if fold_search_kana(normalized(value)) != field_text:
                            value = field_text
                        match = (term, label, value)
                        if match not in matches:
                            matches.append(match)
        return dict(path=path, vehicle=row['product_id'], sheet=row['sheet'], row=row['row_number'],
                    assy=row['assy'], name=row['source_name'], bom_match=bom_match, matches=matches,
                    pdfs=[(number, self.pdfs_by_number[number]) for number in numbers])


class Catalog:
    def __init__(self, database, rules=DEFAULT_RULES):
        self.info = metadata(database)
        with connect(database, True) as db:
            self.assy_aliases = read_assy_aliases(db)
            self.rows = [dict(row) for row in db.execute('''
                SELECT p.*,s.name AS sheet,w.path,w.folder,w.name AS filename,w.mtime,w.size
                FROM parts p JOIN sheets s ON s.id=p.sheet_id JOIN workbooks w ON w.id=s.workbook_id
                ORDER BY w.path,s.position,s.id,p.row_number,p.id''')]
        names = defaultdict(lambda: defaultdict(set))
        workbooks = {}
        previous, last_pg = None, ''
        for row in self.rows:
            if row['sheet_id'] != previous:
                last_pg, previous = '', row['sheet_id']
            pg = str(row['pg'] or '').strip()
            if pg in ('↑', '↓'):
                pg = last_pg
            elif pg and pg.lower() not in ('nan', 'none'):
                last_pg = pg
            number = normalize_identifier(row['number'])
            resolved_pg = normalize_identifier(pg)
            row['resolved_pg'] = resolved_pg
            identifier = number if pdf_keyword(number) else resolved_pg
            source_material = str(row['material'] or '')
            compact = compact_material(source_material)
            material = display_material(compact)
            row['identifier'], row['keyword'], row['material'] = identifier, pdf_keyword(identifier), material
            row['source_pg'], row['source_material'] = pg, source_material
            row['source_name'] = str(row['name'] or '')
            row['assy'] = self.assy_aliases.get(row['sheet'], row['sheet'])
            filename = row['filename']
            if filename not in workbooks:
                stem = Path(filename).stem
                workbooks[filename] = stem, fold_search_kana(normalized(stem))
            row['workbook_stem'], row['workbook_search'] = workbooks[filename]
            # Published snapshots store the absolute workbook path first,
            # followed by the five source fields separated by NUL.
            if row['search_text'].count('\0') == 5:
                _, _, row['search_text'] = row['search_text'].partition('\0')
            # Arrow PG is the same source row's inherited identifier, so searching
            # its actual number must find this row too (before grouping).
            aliases = search_aliases(row, pg, number, source_material, compact, material)
            row['search_text'] += ''.join('\0' + normalized(value) for _, value in aliases)
            row['search_text'] = fold_search_kana(row['search_text'])
            match = VEHICLE_PREFIX.match(row['filename'])
            row['product_id'] = match[1] if match else ''
            row['key'] = part_key(identifier, material, row['path'], row['sheet'], row['row_number'])
            row['eligible'] = eligible(number, row['pg'], pg, row['quantity'], row['color'], rules)
            row['name'] = fullwidth_part_name(row['source_name'])
            name = row['name'].strip()
            if name and row['eligible']:
                # An unidentified workbook is one source, never guessed into a product ID.
                names[row['key']][name].add(row['product_id'] or row['path'])
        self.names = {key: min(options, key=lambda name: (-len(options[name]), normalized(name), name))
                      for key, options in names.items()}
        self.folders = sorted({r['folder'] for r in self.rows})
        self.sheets = sorted({r['assy'] for r in self.rows})

    def matching_rows(self, *, contains='', excludes='', folders=(), sheets=(), ids='', start='', end='', vehicles=None,
                      workbook_names=False,
                      pdfs_by_number=None, progress=None, progress_label='明細検索・部品集約'):
        included_terms = SearchTerms(parse_search_query(contains))
        excluded_terms = SearchTerms(parse_search_query(excludes))
        ids = set(filter(None, re.split(r'[\s,、]+', ids.strip())))
        if any(not re.fullmatch('[0-9]{4}', value) for value in ids):
            raise ValueError('車番は4桁の数字を空白またはカンマで区切ってください')
        if vehicles is not None:
            allowed = ids & vehicles if ids else vehicles
        else:
            allowed = ids or None
        begin, finish = date_bound(start), date_bound(end, True)
        if begin is not None and finish is not None and begin >= finish:
            raise ValueError('元Excel更新日の開始日が終了日より後です')
        total = len(self.rows)
        for index, row in enumerate(self.rows, 1):
            if progress and (index == 1 or index % 500 == 0 or index == total):
                progress((f'{progress_label}：{index}/{total}明細', index / total))
            if not row['eligible']:
                continue
            if folders and not any(row['folder'] == f or row['folder'].replace('\\', '/').startswith(f.replace('\\', '/').rstrip('/') + '/') for f in folders):
                continue
            if sheets and row['assy'] not in sheets or allowed is not None and row['product_id'] not in allowed:
                continue
            if begin is not None and row['mtime'] < begin or finish is not None and row['mtime'] >= finish:
                continue
            text = row['search_text']
            if workbook_names:
                text += '\0' + row['workbook_search']
            if excluded_terms.matches_any(text):
                continue
            numbers = ()
            if pdfs_by_number:
                numbers = tuple(number for number in (
                    drawing_numbers(normalize_identifier(row['number'])) + drawing_numbers(row['resolved_pg'])
                ) if number in pdfs_by_number)
            if numbers or included_terms.matches_all(text):
                yield row, numbers

    def search(self, *, progress=None, max_results=None, pdfs_by_number=None, evidence=None, **conditions):
        groups = {}
        group_numbers = defaultdict(dict)
        seen_occurrences = set()
        for row, numbers in self.matching_rows(progress=progress, pdfs_by_number=pdfs_by_number, **conditions):
            key = row['key']
            if key not in groups:
                if max_results is not None and len(groups) >= max_results:
                    raise SearchLimitExceeded(max_results, '部品')
                groups[key] = dict(key=key, name=self.names.get(key, '品名未登録'), identifier=row['identifier'],
                                   material=row['material'], keyword=row['keyword'], occurrences=[], pdfs=[], pdf_status='PDF索引未取得')
            occurrence = dict(path=str(Path(self.info['root']) / row['path']), sheet=row['sheet'],
                              product_id=row['product_id'], name=row['name'], row=row['row_number'], folder=row['folder'],
                              mtime=row['mtime'])
            identity = (key, *occurrence.values())
            if identity not in seen_occurrences:
                seen_occurrences.add(identity)
                groups[key]['occurrences'].append(occurrence)
            if evidence is not None:
                evidence.add(row, numbers, pdfs_by_number)
            for number in numbers:
                group_numbers[key][number] = None
        for key, numbers in group_numbers.items():
            groups[key]['pdfs'] = list(dict.fromkeys(path for number in numbers for path in pdfs_by_number[number]))
        return sorted(groups.values(), key=lambda item: (item['identifier'], item['material'], item['key']))

    def search_sheets(self, *, progress=None, max_results=None, **conditions):
        groups = {}
        for row, _ in self.matching_rows(progress=progress, progress_label='明細検索・シート集約', **conditions):
            key = row['sheet_id']
            if key not in groups:
                if max_results is not None and len(groups) >= max_results:
                    raise SearchLimitExceeded(max_results, 'シート')
                groups[key] = {name: row[name] for name in ('path', 'sheet', 'mtime', 'size', 'product_id')}
                groups[key].update(root=self.info['root'], hits=0)
            groups[key]['hits'] += 1
        return list(groups.values())


def attach_pdfs(groups, paths, progress=None):
    """Match A's normalized substring semantics; cache repeats across materials."""
    def norm(text):
        return re.sub(r'\s+', ' ', str(text).translate(FULLWIDTH_ALNUM).strip().lower())
    index = [(str(p), norm(Path(p).name)) for p in paths]
    cache = {}
    for index_number, group in enumerate(groups, 1):
        if progress and (index_number == 1 or index_number % 20 == 0 or index_number == len(groups)):
            progress((f'PDF候補の照合：{index_number}/{len(groups)}部品', index_number / len(groups)))
        key = norm(group['keyword'])
        if key not in cache:
            cache[key] = [path for path, name in index if key and key in name]
        candidates = {}
        for path in (*cache[key], *group['pdfs']):
            candidates.setdefault(path_key(path), path)
        group['pdfs'] = list(candidates.values())
        group['pdf_status'] = f"{len(group['pdfs'])}件" if group['pdfs'] else '未検出'
    return groups
