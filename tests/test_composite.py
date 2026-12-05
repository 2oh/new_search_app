from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT/'tools'))
import composite_catalog as catalog
import composite_stock as stock
from composite_export import export_parts
from composite_fixture import create
import pdf_catalog
from openpyxl import load_workbook


class CompositeTests(unittest.TestCase):
    def test_specification_vehicle_intersection_in_part_and_sheet_results(self):
        for search in (self.catalog.search, self.catalog.search_sheets):
            self.assertTrue(search(ids='0001', vehicles={'0001', '1002'}))
            self.assertEqual(search(ids='0001', vehicles={'1002'}), [])
            self.assertEqual(search(vehicles=set()), [])
            self.assertTrue(search(ids='0001'))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.database = self.root/'bom.sqlite'
        create(self.database, self.root/'books')
        self.catalog = catalog.Catalog(self.database)

    def test_row_filters_and_representative(self):
        all_groups = self.catalog.search()
        ss = next(g for g in all_groups if g['identifier'] == 'U123' and g['material'] == 'SS400')
        self.assertEqual(ss['name'], 'ブラケット')  # 2 products vs 1 product with 3 rows
        filtered = self.catalog.search(ids='1002', contains='取付金具')
        self.assertEqual(filtered[0]['name'], 'ブラケット')
        self.assertEqual({o['product_id'] for o in filtered[0]['occurrences']}, {'1002'})
        self.assertEqual(self.catalog.search(contains='取付金具 ブラケット'), [])
        self.assertEqual(len([g for g in all_groups if not g['identifier']]), 0)
        self.assertEqual(len(self.catalog.search(ids='0001', contains='A5052')), 1)
        arrow = self.catalog.search(ids='0001', contains='A5052')[0]
        self.assertEqual((arrow['identifier'], arrow['keyword']), ('U123', '123'))
        self.assertEqual(len(self.catalog.search(ids='0001', contains='U123')), 2)
        self.assertNotEqual(arrow['key'], ss['key'])
        self.assertEqual(len(self.catalog.search(ids='0001,1002', folders=['タイプA'], sheets=['架台'], excludes='A5052')), 1)
        self.assertEqual({o['product_id'] for g in self.catalog.search(start='2026-11-11',end='2026-11-11') for o in g['occurrences']}, {'0001'})
        with self.assertRaises(ValueError): self.catalog.search(ids='1')
        with self.assertRaises(ValueError): self.catalog.search(start='2026-12-01',end='2026-11-01')
        self.assertTrue(any(o['product_id'] == '' for g in all_groups for o in g['occurrences']))

    def test_stock_pdf_links_and_atomic_export(self):
        paths = [self.root/'123 first.pdf', self.root/'123 second.pdf']
        groups = catalog.attach_pdfs(self.catalog.search(ids='0001', contains='SS400'), paths)
        items = stock.add([], groups)
        items = stock.add(items, catalog.attach_pdfs(self.catalog.search(ids='1002',contains='取付金具'), paths))
        self.assertEqual(len(items), 1)
        self.assertEqual({o['product_id'] for o in items[0]['occurrences']}, {'0001','1002'})
        self.assertEqual(len(items[0]['pdfs']), 2)
        filename = self.root/'part_stock.json'
        stock.save(filename, items)
        self.assertEqual(stock.load(filename), items)
        target = self.root/'output.xlsx'
        items[0]['name'] = '=test'
        export_parts(items, target)
        with target.open('rb') as stream:
            wb = load_workbook(stream)
            sheet = wb.active
            self.assertEqual(sheet.max_row, 3)
            self.assertEqual(sheet['A2'].data_type, 's')
            self.assertEqual(sheet['A2'].value, '＝ｔｅｓｔ')
            self.assertIsNone(sheet['A3'].value)
            self.assertEqual(sheet['E2'].value, '0001, 1002')
            self.assertEqual(sheet['D3'].hyperlink.target, paths[1].as_uri())
            wb.close()
        previous = target.read_bytes()
        with patch('composite_export.os.replace', side_effect=OSError('disk')):
            with self.assertRaises(OSError): export_parts(items, target)
        self.assertEqual(previous, target.read_bytes())
        self.assertFalse(list(self.root.glob('.parts-*')))
        self.assertEqual(stock.add(items, groups)[0]['name'], groups[0]['name'])

    def test_width_variants_share_representative_name_and_remain_searchable(self):
        halfwidth = 'ｷﾞﾔ A-1'
        fullwidth = 'ギヤ　Ａ－１'
        names = {1: halfwidth, 3: halfwidth, 5: 'ガイド', 6: 'ガイド', 7: 'ガイド', 9: fullwidth}
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executemany('UPDATE parts SET name=?,search_text=? WHERE id=?',
                           [(name, catalog.normalized(f'{name}\0SS400\0U123'), key) for key, name in names.items()])
        original = self.database.read_bytes()
        model = catalog.Catalog(self.database)
        self.assertTrue(model.search(ids='0001', contains='SS400'))
        for query in (halfwidth, fullwidth, 'ギヤ A-1'):
            group, = model.search(contains=f'"{query}"')
            self.assertEqual((group['name'], group['identifier'], group['material']), (fullwidth, 'U123', 'SS400'))
            self.assertEqual({o['product_id'] for o in group['occurrences']}, {'0001', '1003'})
            self.assertEqual({o['name'] for o in group['occurrences']}, {fullwidth})
            self.assertTrue(model.search_sheets(contains=f'"{query}"'))
            self.assertEqual(model.search(excludes=f'"{query}"', ids='0001', contains='SS400'), [])
        guide, = model.search(contains='ガイド')
        self.assertEqual(guide['name'], fullwidth)
        self.assertEqual(self.database.read_bytes(), original)

        items = stock.add([], [group])
        items[0]['name'] = halfwidth
        items[0]['occurrences'][0]['name'] = halfwidth
        path = self.root/'old_stock.json'
        stock.save(path, items)
        original_stock = path.read_bytes()
        loaded = stock.load(path)
        self.assertEqual(loaded[0]['name'], fullwidth)
        self.assertEqual(stock.add(loaded, [group]), loaded)
        self.assertEqual(path.read_bytes(), original_stock)

    def test_body_type_display_keeps_raw_catalog_paths_and_nested_filter(self):
        folder = 'ﾋｯﾌﾟﾀﾞｳﾝ(ﾃｰﾙｽﾛｰﾌﾟ)'
        nested = folder + r'\サブ'
        path = nested + r'\0001_製品.xlsx'
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute('UPDATE workbooks SET folder=?,path=? WHERE id=1', (nested, path))
        choices = catalog.load_filter_choices(self.database)
        self.assertIn(nested, choices.folders)
        self.assertEqual(catalog.display_bom_folder(nested), r'テールスロープ\サブ')
        self.assertEqual(catalog.display_bom_folder('ヒップダウン（テールスロープ）'), 'テールスロープ')
        self.assertEqual(catalog.display_bom_folder('ヒップダウン'), 'ヒップダウン')
        model = catalog.Catalog(self.database)
        group, = model.search(folders=[folder], contains='SS400')
        self.assertEqual({o['folder'] for o in group['occurrences']}, {nested})
        self.assertEqual({o['path'] for o in group['occurrences']}, {str((self.root/'books').resolve()/path)})
        sheet, = model.search_sheets(folders=[folder])
        self.assertEqual(sheet['path'], path)

    def test_material_grouping_formats_spaces_and_fullwidth_alnum(self):
        examples = (
            'SUS301L t3.0 #600', 'ＳＵＳ３０１Ｌ　ｔ３.０\t#６００', 'SUS', 'S45C φ20', 'S45C 20',
            'ＤＯＭＥＸ700 t3', 'STRENX700t3',
        )
        with closing(sqlite3.connect(self.database)) as db, db:
            for part_id, material in enumerate(examples, 1):
                db.execute('UPDATE parts SET pg=?, material=?, search_text=? WHERE id=?',
                           ('U810001', material, catalog.normalized(material), part_id))
        original = self.database.read_bytes()
        model = catalog.Catalog(self.database)
        groups = [group for group in model.search() if group['identifier'] == 'U810001']
        self.assertEqual({group['material'] for group in groups},
                         {'SUS301L t3.0#600', 'SUS', 'S45C φ20', 'S45C20', 'STRENX700 t3'})
        renamed, = model.search(contains='STRENX700')
        self.assertEqual(len(renamed['occurrences']), 2)
        compact_match, = model.search(contains='SUS301Lt3.0#600')
        self.assertEqual(len(compact_match['occurrences']), 2)
        spaced_match, = model.search(contains='"SUS301L t3.0 #600"')
        self.assertEqual(len(spaced_match['occurrences']), 1)
        self.assertEqual(model.search(contains='"SUS301L t3.0#600"'), [compact_match])
        self.assertFalse(any(group['material'] == 'SUS301L t3.0#600'
                             for group in model.search(excludes='SUS301Lt3.0#600')))
        self.assertEqual(self.database.read_bytes(), original)

    def test_load_legacy_stock_merges_space_variants(self):
        samples = [next(group for group in self.catalog.search(ids=vehicle, contains='SS400')
                        if group['identifier'] == 'U123') for vehicle in ('0001', '1002')]
        rows = []
        for index, (sample, material) in enumerate(zip(samples, ('SUS301Lt3.0', 'ＳＵＳ３０１Ｌ　ｔ３.０'))):
            rows.append(dict(sample, key=json.dumps([sample['identifier'], material], ensure_ascii=False),
                             material=material, selected=bool(index), pdfs=[str(self.root/f'{index}.pdf')]))
        path = self.root/'legacy_stock.json'
        stock.save(path, rows)
        original = path.read_bytes()
        merged, = stock.load(path)
        self.assertEqual(merged['material'], 'SUS301L t3.0')
        self.assertEqual(json.loads(merged['key']), ['U123', 'SUS301L t3.0'])
        self.assertTrue(merged['selected'])
        self.assertEqual({item['product_id'] for item in merged['occurrences']}, {'0001', '1002'})
        self.assertEqual(merged['pdfs'], rows[0]['pdfs'] + rows[1]['pdfs'])
        self.assertEqual(path.read_bytes(), original)
        stock.save(path, [merged])
        self.assertEqual(stock.load(path), [merged])

    def test_assy_aliases_filter_without_renaming_original_sheets(self):
        self.assertIn('ASSY2', self.catalog.sheets)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute('CREATE TABLE assy_aliases(original_name TEXT PRIMARY KEY, display_name TEXT NOT NULL)')
            db.executemany('INSERT INTO assy_aliases VALUES(?,?)',
                           [('架台', '台枠'), ('ASSY2', '台枠'), ('台枠', '別名')])
        model = catalog.Catalog(self.database)
        self.assertIn('台枠', model.sheets)
        self.assertIn('補助', model.sheets)
        self.assertNotIn('ASSY2', model.sheets)
        self.assertNotIn('別名', model.sheets)
        filtered = model.search(sheets=['台枠'])
        self.assertEqual({occ['sheet'] for group in filtered for occ in group['occurrences']}, {'架台', 'ASSY2'})
        self.assertEqual(model.search(contains='台枠'), filtered)
        self.assertTrue(model.search(contains='ASSY2'))
        self.assertEqual({row['sheet'] for row in model.search_sheets(sheets=['台枠'])}, {'架台', 'ASSY2'})

    def test_filter_choices_match_catalog_with_and_without_aliases(self):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executemany('INSERT INTO workbooks VALUES (?,?,?,?,?,?)', [
                (5, '直下.xlsx', '', '直下.xlsx', 0, 0),
                (6, '空/空.xlsx', '空', '空.xlsx', 0, 0),
            ])
            db.executemany('INSERT INTO sheets VALUES (?,?,?,?,?)', [
                (5, 5, '抽出対象外のみ', 0, 1), (6, 6, '明細なし', 0, 1),
            ])
            db.execute("INSERT INTO parts VALUES (99,5,2,'','','番号なし','1','','','','')")
        for aliases in ({}, {'架台': '台枠', 'ASSY2': '台枠', '台枠': '未使用'}):
            if aliases:
                with closing(sqlite3.connect(self.database)) as db, db:
                    db.execute('CREATE TABLE assy_aliases(original_name TEXT, display_name TEXT)')
                    db.executemany('INSERT INTO assy_aliases VALUES (?,?)', aliases.items())
            original = self.database.read_bytes()
            choices = catalog.load_filter_choices(self.database)
            model = catalog.Catalog(self.database)
            self.assertEqual(sorted(choices.folders), model.folders)
            self.assertEqual(sorted(choices.sheets), model.sheets)
            self.assertEqual(choices.assy_aliases, aliases)
            self.assertEqual(choices.folders, {'', 'タイプA', 'タイプB'})
            self.assertIn('抽出対象外のみ', choices.sheets)
            self.assertNotIn('明細なし', choices.sheets)
            self.assertEqual(self.database.read_bytes(), original)

    def test_filter_choices_reject_unsupported_or_invalid_snapshot(self):
        with self.assertRaises(sqlite3.Error):
            catalog.load_filter_choices(self.root/'missing.sqlite')
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE metadata SET value='0' WHERE key='version'")
        with self.assertRaisesRegex(ValueError, '未対応'):
            catalog.load_filter_choices(self.database)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE metadata SET value='2' WHERE key='version'")
            db.executescript("CREATE TABLE assy_aliases(original_name TEXT, display_name TEXT);"
                             "INSERT INTO assy_aliases VALUES ('架台','');")
        with self.assertRaisesRegex(ValueError, 'ASSY名対応表'):
            catalog.load_filter_choices(self.database)

    def test_sync_keeps_previous_on_failure(self):
        folder = self.root/'publish'
        folder.mkdir()
        name = 'catalog-' + 'a'*32 + '.sqlite'
        data = folder/name
        data.write_bytes(self.database.read_bytes())
        manifest = dict(file=name, sha256=pdf_catalog.digest(data),size=data.stat().st_size,updated=catalog.metadata(data)['updated'])
        pdf_catalog.save_json(folder/'latest.json', manifest)
        local = self.root/'local.sqlite'
        self.assertTrue(catalog.sync(folder,local))
        self.assertFalse(catalog.sync(folder,local))
        previous = local.read_bytes()
        data.write_bytes(b'broken')
        local.unlink()
        local.write_bytes(previous + b' ')  # force a transfer
        old = local.read_bytes()
        with self.assertRaises(ValueError): catalog.sync(folder,local)
        self.assertEqual(local.read_bytes(), old)
        manifest['file'] = '../outside.sqlite'
        pdf_catalog.save_json(folder/'latest.json',manifest)
        with self.assertRaises(ValueError): catalog.sync(folder,local)

    def test_stock_snapshot_date_backward_compatibility(self):
        groups = self.catalog.search(ids='0001', contains='SS400')
        legacy = deepcopy(groups)
        for group in legacy:
            for occurrence in group['occurrences']:
                occurrence.pop('mtime')
        items = stock.add([], legacy)
        count = len(items[0]['occurrences'])
        updated = stock.add(items, groups)
        self.assertEqual(len(updated[0]['occurrences']), count)
        self.assertTrue(all(o['mtime'] for o in updated[0]['occurrences']))
        stock.save(self.root/'stock.json', updated)
        self.assertEqual(stock.load(self.root/'stock.json'), updated)


if __name__ == '__main__':
    unittest.main()
