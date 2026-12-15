import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import Workbook
from openpyxl.styles import PatternFill

from pdf_catalog import connect, digest, save_json
from specification_batch import main
from specification_catalog import FIELDS, HEADERS, KIND, MANIFEST, SHEET, SOURCE_NAME, matching_vehicles, options, sync, validate, vehicle_details


def make_workbook(path, *, duplicate=False):
    book = Workbook()
    sheet = book.active
    sheet.title = SHEET
    for column, header in HEADERS.items():
        sheet.cell(2, column, header)
    cells = {
        3: {2: '０００１-枝番', 5: 'Ａ社 ﾃｽﾄ', 6: '日産ﾃﾞｨｰｾﾞﾙ', 7: 'A B C', 8: '２ＡＢ－ＣＤ－１２',
            9: '１２', 10: 'A 型', 11: 'ｸﾚｰﾝ付', 12: 'ﾃ ｽﾄ', 18: '２４８５', 26: '２０００', 27: '有'},
        4: {2: '0002', 6: '扶桑', 8: '無効', 9: '９'},
        5: {2: '0002' if duplicate else '0013', 8: 'ＡＢＣ-特装／１２'},
        6: {2: '0004', 6: '三菱ふそう', 12: 'ABC', 18: '2500mm'},
        7: {},
        8: {2: 6, 6: '日野', 18: 2500},
        9: {2: '0007', 6: 'いすゞ', 18: 2500},
        10: {2: '未採番'},
    }
    yellow = PatternFill(patternType='solid', fgColor='FFFF00')
    orange = PatternFill(patternType='solid', fgColor='FFA500')
    for row, values in cells.items():
        for column, entry in values.items():
            sheet.cell(row, column, entry)
        if 3 <= row <= 7:
            sheet.cell(row, 2).fill = yellow if row <= 5 else orange
    book.save(path)
    book.close()


class SpecificationBatchTest(unittest.TestCase):
    def test_configured_work_db_survives_publish_failure_and_reuses_path(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / SOURCE_NAME
            make_workbook(source)
            config = root / 'db_update_config.json'
            config.write_text(json.dumps(dict(publish='share', logs='logs',
                                              specification=dict(root='.', database='work/spec.sqlite'))),
                              encoding='utf-8')
            args = ['--config', str(config)]
            database = root / 'work/spec.sqlite'
            share = root / 'share'
            manifest = share / MANIFEST
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(args), 0)
                previous_database = database.read_bytes()
                previous_manifest = manifest.read_bytes()
                snapshots = list(share.glob('*.sqlite'))
                book = Workbook()
                sheet = book.active
                sheet.title = SHEET
                for column, header in HEADERS.items():
                    sheet.cell(2, column, header)
                sheet.cell(3, 2, '0050')
                book.save(source)
                book.close()

                with patch('specification_batch.save_json', side_effect=PermissionError('manifest read-only')):
                    self.assertEqual(main(args), 1)
                self.assertEqual(database.read_bytes(), previous_database)
                self.assertEqual(manifest.read_bytes(), previous_manifest)
                self.assertEqual(list(share.glob('*.sqlite')), snapshots)
                self.assertEqual(list(database.parent.glob('.spec-build-*')), [])

                self.assertEqual(main(args), 0)
                self.assertEqual(set(vehicle_details(database)), {'0050'})

                with connect(database.with_name('other.sqlite')) as unrelated, unrelated:
                    unrelated.execute('CREATE TABLE records (id INTEGER)')
                other = database.with_name('other.sqlite')
                other_bytes = other.read_bytes()
                latest_manifest = manifest.read_bytes()
                config.write_text(json.dumps(dict(publish='share', logs='logs',
                                                  specification=dict(root='.', database='work/other.sqlite'))),
                                  encoding='utf-8')
                self.assertEqual(main(args), 1)
                self.assertEqual(other.read_bytes(), other_bytes)
                self.assertEqual(manifest.read_bytes(), latest_manifest)

    def test_publish_search_and_preserve_previous_snapshot(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / SOURCE_NAME
            make_workbook(source)
            config = root / 'specification_config.json'
            config.write_text(json.dumps(dict(root='.', publish='share', logs='logs')), encoding='utf-8')
            captured = io.StringIO()
            with redirect_stdout(captured):
                self.assertEqual(main(['--config', str(config)]), 0, captured.getvalue())
            share = root / 'share'
            manifest_path = share / MANIFEST
            manifest_text = manifest_path.read_text(encoding='utf-8')
            manifest = json.loads(manifest_text)
            database = share / manifest['file']
            self.assertEqual(manifest['sha256'], digest(database))
            self.assertEqual(validate(database)['count'], '6')
            with connect(database, True) as db:
                rows = db.execute('SELECT * FROM specifications ORDER BY vehicle').fetchall()
            self.assertEqual([row['vehicle'] for row in rows], ['0001', '0002', '0004', '0006', '0007', '0013'])
            self.assertNotIn('last_vehicle', rows[0].keys())
            self.assertEqual(tuple(rows[0])[1:], (3, 'Ａ社テスト', 'ＵＤ', 'ＡＢＣ', 'CD－12', '2AB', '１２', 'Ａ型',
                                                  'クレーン', 'テスト', '2486', '２０００', '有り'))
            self.assertEqual(rows[1]['model_code'], '無効')
            self.assertEqual((rows[2]['maker'], rows[2]['deck_width'], rows[2]['crane_jack'],
                              rows[2]['ladder']), ('三菱ふそう', None, 'ジャッキ', '無し'))
            self.assertEqual(rows[3]['crane_jack'], 'なし')
            self.assertEqual((rows[-1]['model_code'], rows[-1]['emissions']), ('特装／12', 'ABC'))
            self.assertEqual(matching_vehicles(database, {'maker': ['ＵＤ', '日野'], 'deck_width': ['2486', '2500']}),
                             {'0001', '0006'})
            self.assertEqual(matching_vehicles(database, {'maker': ['該当なし']}), set())
            self.assertEqual(set(options(database, 'maker')), {'ＵＤ', '三菱ふそう', '日野', 'いすゞ'})
            self.assertEqual(options(database, 'gvw'), ['９', '１２'])
            self.assertEqual(options(database, 'emissions'), ['2AB', 'ABC'])
            self.assertEqual(set(options(database, 'maker', vehicles={'0001', '0007', '0013'})), {'ＵＤ', 'いすゞ'})
            self.assertEqual(options(database, 'gvw', vehicles=set()), [])
            self.assertEqual(vehicle_details(database)['0001'], ('ＵＤ', 'Ａ型'))
            self.assertIn('登録詳細一覧!R6 / 車番 0004 / 荷台幅', captured.getvalue())
            self.assertIn('B10', captured.getvalue())
            self.assertNotIn('H4', captured.getvalue())
            self.assertNotIn('B7', captured.getvalue())
            self.assertIn('警告 2 件', captured.getvalue())

            make_workbook(source, duplicate=True)
            with redirect_stdout(captured):
                self.assertEqual(main(['--config', str(config)]), 1)
            self.assertIn('B5 / 車番 0002 が重複しています', captured.getvalue())
            self.assertEqual(manifest_path.read_text(encoding='utf-8'), manifest_text)
            self.assertEqual(list(share.glob('*.sqlite')), [database])

            local = root / 'local.sqlite'
            self.assertIsNone(sync(root, local))
            self.assertTrue(sync(share, local))
            self.assertFalse(sync(share, local))
            before = local.read_bytes()
            save_json(manifest_path, dict(manifest, sha256='a' * 64))
            with self.assertRaisesRegex(ValueError, '転送検証'):
                sync(share, local)
            self.assertEqual(local.read_bytes(), before)

    def test_previous_format_is_readable(self):
        with TemporaryDirectory() as temp:
            db_path = Path(temp) / 'legacy.sqlite'
            with connect(db_path) as db, db:
                db.execute('CREATE TABLE metadata (key TEXT, value TEXT)')
                db.executemany('INSERT INTO metadata VALUES (?, ?)',
                               dict(kind=KIND, schema='1', groups='1', count='3',
                                    updated='2026-11-30T01:02:03').items())
                fields = ', '.join(f'{field} TEXT' for field in FIELDS if field != 'emissions')
                db.execute(f'CREATE TABLE specifications (first_vehicle TEXT, last_vehicle TEXT, {fields})')
                db.execute('INSERT INTO specifications (first_vehicle, last_vehicle, maker, deck_width) '
                           "VALUES ('0001', '0003', '扶桑', '2485')")
            self.assertEqual(validate(db_path)['schema'], '1')
            self.assertEqual(options(db_path, 'emissions'), [])
            self.assertEqual(options(db_path, 'maker'), ['三菱ふそう'])
            self.assertEqual(options(db_path, 'deck_width'), ['2486'])
            self.assertEqual(options(db_path, 'deck_width', vehicles={'0002'}), ['2486'])
            self.assertEqual(options(db_path, 'maker', vehicles={'0004'}), [])
            self.assertEqual(matching_vehicles(db_path, {'maker': ['三菱ふそう'], 'deck_width': ['2486']}),
                             {'0001', '0002', '0003'})
            self.assertEqual(vehicle_details(db_path), {number: ('三菱ふそう', None)
                             for number in ('0001', '0002', '0003')})
            self.assertEqual(vehicle_details(db_path.with_name('missing.sqlite')), {})


if __name__ == '__main__':
    unittest.main()
