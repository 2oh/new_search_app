import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import Workbook
from openpyxl.styles import PatternFill

from pdf_catalog import connect, digest, save_json
from specification_batch import main
from specification_catalog import HEADERS, MANIFEST, SHEET, SOURCE_NAME, matching_vehicles, options, sync, validate


def make_workbook(path, *, broken_group=False):
    book = Workbook()
    sheet = book.active
    sheet.title = SHEET
    for column, header in HEADERS.items():
        sheet.cell(2, column, header)
    cells = {
        3: {2: '０００１-枝番', 5: 'Ａ社 ﾃｽﾄ', 6: '日産ﾃﾞｨｰｾﾞﾙ', 7: 'ABC', 8: 'ＡＢ１２',
            9: '１２', 10: 'A型', 11: 'クレーン付', 12: 'ﾃｽﾄ', 18: '２５００', 26: '２０００', 27: '有'},
        4: {2: '0002', 6: '先頭行を使用するため無視', 8: '無効'},
        5: {2: '0013' if broken_group else '0003'},
        6: {2: '0004', 6: '三菱ふそう', 12: 'ABC', 18: '2500mm'},
        7: {2: '0005'},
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
            self.assertEqual(validate(database)['count'], '7')
            with connect(database, True) as db:
                rows = db.execute('SELECT * FROM specifications ORDER BY first_vehicle').fetchall()
            self.assertEqual([(row['first_vehicle'], row['last_vehicle']) for row in rows],
                             [('0001', '0003'), ('0004', '0005'), ('0006', None), ('0007', None)])
            self.assertEqual(tuple(rows[0])[2:], (3, 'Ａ社　テスト', 'ＵＤ', 'ＡＢＣ', 'AB12', '12', 'Ａ型',
                                                   'クレーン', 'テスト', '2500', '2000', '有り'))
            self.assertEqual((rows[1]['maker'], rows[1]['deck_width'], rows[1]['crane_jack'],
                              rows[1]['ladder']), ('扶桑', None, 'ジャッキ', '無し'))
            self.assertEqual(rows[2]['crane_jack'], 'なし')
            self.assertEqual(matching_vehicles(database, {'maker': ['ＵＤ', '日野'], 'deck_width': ['2500']}),
                             {'0001', '0002', '0003', '0006'})
            self.assertEqual(matching_vehicles(database, {'maker': ['該当なし']}), set())
            self.assertEqual(set(options(database, 'maker')), {'ＵＤ', '扶桑', '日野', 'いすゞ'})
            self.assertIn('R6 / 車番 0004', captured.getvalue())
            self.assertIn('B10', captured.getvalue())
            self.assertNotIn('H4', captured.getvalue())

            make_workbook(source, broken_group=True)
            with redirect_stdout(captured):
                self.assertEqual(main(['--config', str(config)]), 1)
            self.assertIn('B5 / 同色グループの車番が連番ではありません', captured.getvalue())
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


if __name__ == '__main__':
    unittest.main()
