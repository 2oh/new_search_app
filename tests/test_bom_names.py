"""Verify identical source and indexed names, including original Excel font metadata."""
from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

from bom_batch.catalog import extract_book, ingest
from main import extract_data_from_excel


class HeadingNamesTest(unittest.TestCase):
    def test_original_and_published_names(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'タイプ').mkdir()
            path = root / 'タイプ' / '1234 テスト.xlsx'
            wb = Workbook()
            ws = wb.active
            ws.append(['品番', 'PG名', '品名', None, '材料', '数量'])
            for major, detail, active in [
                ('（台枠）', None, False), ('左板', None, True), (None, '補強', True),
                (None, None, False), ('独立', None, True),
                ('荷台', None, False), ('右板', None, True),
                (None, None, False), ('通常', None, False), (None, '従来', True),
                ('(架台)', None, False), ('部品', None, True)]:
                ws.append([str(1000000 + ws.max_row) if active else None, None, major,
                           detail, None, 1 if active else None])
                if major == '荷台':
                    ws.cell(ws.max_row, 3).font = Font(bold=True)
            wb.save(path)
            wb.close()
            frame = extract_data_from_excel(path, ws.title,
                        {'品番': 0, 'PG名': 1, '品名': 2, '材料': 4, '数量': 5}, 0)
            names = ['（台枠）\n左板', '（台枠）\n左板\n補強', '独立', '荷台\n右板', '通常\n従来', '（架台）\n部品']
            self.assertEqual(frame['品名'].tolist(), names)
            # Published names retain source width. The direct UI renders names fullwidth.
            names = [*names[:-1], '(架台)\n部品']
            rows = extract_book(path)[0][3]
            self.assertEqual([row[3] for row in rows], names)
            self.assertIn('荷台', rows[3][7])
            database = root / 'parts.sqlite'
            ingest(root, database)
            with closing(sqlite3.connect(database)) as db:
                db.execute("UPDATE metadata SET value='4' WHERE key='extraction_version'")
                db.execute("UPDATE parts SET name='旧データ'")
                db.commit()
            self.assertEqual(ingest(root, database)['updated'], 1)
            self.assertEqual(ingest(root, database)['unchanged'], 1)
            with closing(sqlite3.connect(database)) as db:
                self.assertEqual([row[0] for row in db.execute('SELECT name FROM parts ORDER BY row_number')], names)
