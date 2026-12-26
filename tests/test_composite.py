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
from normal_search import SearchLimitExceeded
from part_rules import space_after_thickness
import pdf_catalog
from openpyxl import load_workbook


class CompositeTests(unittest.TestCase):
    def test_workbook_stem_opt_in_with_includes_excludes_and_details(self):
        for search in (self.catalog.search, self.catalog.search_sheets):
            self.assertEqual(search(contains='1002_製品$'), [])
            self.assertEqual(search(contains='タイプB', workbook_names=True), [])
            self.assertEqual(search(contains='xlsx$', workbook_names=True), [])
            self.assertEqual(search(workbook_names=True), search())
        query = dict(contains='1002_製品$/取付金具', workbook_names=True)
        evidence = catalog.PartSearchEvidence(self.catalog.info['root'], query['contains'], '', False,
                                             workbook_names=True)
        group, = self.catalog.search(**query, evidence=evidence)
        self.assertEqual({item['product_id'] for item in group['occurrences']}, {'1002'})
        details = evidence.detail(group['key'], 0)
        self.assertTrue(details['bom_match'])
        self.assertIn(('1002_製品$', '構成部品表ファイル名', '1002_製品'), details['matches'])
        self.assertIn(('取付金具', '元品名', '取付金具'), details['matches'])
        sheet, = self.catalog.search_sheets(**query)
        self.assertEqual(sheet['product_id'], '1002')
        excluded = dict(excludes='1002_製品$', workbook_names=True)
        self.assertTrue(self.catalog.search(ids='1002', excludes=excluded['excludes']))
        self.assertEqual(self.catalog.search(ids='1002', **excluded), [])
        self.assertEqual(self.catalog.search_sheets(ids='1002', **excluded), [])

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

    def test_pdf_filename_and_bom_text_union_in_part_and_sheet_search(self):
        fixture = (
            (1, 'H8246103-A', '', '作図 照合', '1'),
            (2, 'G0000100-3', 'U８７６５４３２１', '別製品', '1'),
            (3, '', '↑', '継承PG', '1'),
            (4, 'X5555555', '', '数量ゼロ', '0'),
            (5, 'H01234567', '', '先頭ゼロ', '1'),
            (6, 'H12345678', '', '9桁の一部', '1'),
            (7, 'H18246103', '', '8桁の一部', '1'),
            (8, 'X5555555', '', '除外明細', '1'),
            (9, 'T6006226', '', '作図 照合', '1'),
            (10, 'X2345678', '', '除外PDFのみ', '1'),
            (12, 'P900', '', '9999999 は品名だけ', '1'),
        )
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executemany('UPDATE parts SET number=?,pg=?,name=?,quantity=?,search_text=? WHERE id=?',
                           [(number, pg, name, qty, catalog.normalized('\0'.join((number, pg, name))), key)
                            for key, number, pg, name, qty in fixture])
        model = catalog.Catalog(self.database)
        seed = self.root/'作図 照合【８２４６１０３】87654321-87654321.pdf'
        both = self.root/'作図 照合8246103-A.pdf'
        legacy = self.root/'8246103-A 既存候補.pdf'
        paths = [seed, both, legacy, self.root/'8246103-A NG.pdf', self.root/'T6006226 NG.pdf',
                 self.root/'作図 照合NG【2345678】.pdf',
                 self.root/'作図 照合-01234567-123456789-5555555-9999999.pdf',
                 self.root/'作図-18246103.pdf', self.root/'照合-18246103.pdf']
        query = dict(contains='"作図 照合"', excludes='ＮＧ 除外明細')
        candidates, numbers = catalog.prepare_pdf_search(paths, **query)
        self.assertEqual(numbers['87654321'], [str(seed)])
        self.assertNotIn('12345678', numbers)
        self.assertNotIn('2345678', numbers)
        conditions = dict(query, pdfs_by_number=numbers)
        evidence = catalog.PartSearchEvidence(model.info['root'], query['contains'], query['excludes'], True)
        groups = catalog.attach_pdfs(model.search(**conditions, evidence=evidence), candidates)
        by_number = {g['identifier']: g for g in groups}
        self.assertEqual(set(by_number), {'H8246103-A', 'G0000100-3', 'U87654321', 'H01234567', 'T6006226'})
        self.assertEqual(by_number['H8246103-A']['pdfs'], list(map(str, (both, legacy, seed))))
        self.assertEqual(by_number['G0000100-3']['pdfs'], [str(seed)])
        self.assertEqual(by_number['U87654321']['pdfs'], [str(seed)])
        self.assertEqual(by_number['T6006226']['pdf_status'], '未検出')
        self.assertEqual(by_number['T6006226']['pdfs'], [])
        combined = evidence.detail(by_number['H8246103-A']['key'], 0)
        self.assertTrue(combined['bom_match'])
        self.assertEqual(combined['pdfs'], [('8246103', [str(seed), str(both)])])
        self.assertNotIn(str(legacy), combined['pdfs'][0][1])
        inherited = evidence.detail(by_number['U87654321']['key'], 0)
        self.assertFalse(inherited['bom_match'])
        self.assertEqual(inherited['pdfs'], [('87654321', [str(seed)])])
        self.assertTrue(evidence.detail(by_number['T6006226']['key'], 0)['bom_match'])
        self.assertEqual({r['product_id']: r['hits'] for r in model.search_sheets(**conditions)},
                         {'0001': 3, '1002': 1, '1003': 1})

        extra = dict(folders={'タイプA'}, sheets={'架台'}, start='2026-11-11', end='2026-11-11',
                     ids='0001, 1002', vehicles={'0001', '1003'})
        for search, count in ((model.search, 3), (model.search_sheets, 1)):
            self.assertEqual(len(search(**conditions, **extra)), count)
            for field, value in dict(folders={'タイプB'}, sheets={'ASSY2'}, start='2026-11-12', end='2026-11-10',
                                     ids='1002', vehicles={'1002'}).items():
                mismatch = dict(extra, **{field: value})
                if field == 'start':
                    mismatch.pop('end')
                if field == 'end':
                    mismatch.pop('start')
                self.assertEqual(search(**conditions, **mismatch), [])
            with self.assertRaises(SearchLimitExceeded):
                search(**conditions, max_results=2)

        _, slash_matches = catalog.prepare_pdf_search([seed], contains='作図 照合/８７６５４３２１')
        self.assertEqual(slash_matches['87654321'], [str(seed)])
        _, no_terms = catalog.prepare_pdf_search(paths, excludes='ＮＧ')
        self.assertFalse(no_terms)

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

    def test_match_fields_use_the_same_suffix_kana_and_exclude_checks(self):
        contains, excludes = 'ぶらけっと ＳＳ４００＄', '取付金具'
        evidence = catalog.PartSearchEvidence(self.catalog.info['root'], contains, excludes, False)
        group, = self.catalog.search(contains=contains, excludes=excludes, evidence=evidence)
        self.assertEqual((group['identifier'], group['material']), ('U123', 'SS400'))
        details = [evidence.detail(group['key'], index) for index in range(len(evidence.rows[group['key']]))]
        self.assertEqual({detail['vehicle'] for detail in details}, {'0001', '1003'})
        for detail in details:
            self.assertEqual(detail['matches'], [('ブラケット', '元品名', 'ブラケット'), ('ss400$', '材料', 'SS400')])
            self.assertEqual(detail['pdfs'], [])

    def test_suffix_for_composite_bom_and_pdf_filename_terms(self):
        rows = [(1, 'H8246103', 'AB30'), (2, 'H8765432', 'Ｂ３０１'),
                (5, 'H2222222', 'B30\n後注'), (9, 'H3333333', 'B30（右）')]
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executemany("UPDATE parts SET number=?,pg='',name=?,search_text=? WHERE id=?",
                           [(number, name, catalog.normalized('\0'.join((number, name, 'SS400'))), key)
                            for key, number, name in rows])
        model = catalog.Catalog(self.database)
        valid = self.root / '8765432 B30.pdf'
        later_match = self.root / 'Ｂ３０Ａ B30用 3333333 B30 　.pdf'
        longer = self.root / 'B301 2222222.pdf'
        excluded = self.root / 'B30 2222222 NG.pdf'
        paths = [valid, later_match, longer, excluded]

        def search(contains, excludes):
            candidates, numbers = catalog.prepare_pdf_search(paths, contains=contains, excludes=excludes)
            conditions = dict(contains=contains, excludes=excludes, pdfs_by_number=numbers)
            return candidates, model.search(**conditions), model.search_sheets(**conditions)

        candidates, groups, sheets = search('Ｂ３０＄', 'NG$')
        self.assertEqual([valid, later_match, longer], candidates)
        self.assertEqual({g['identifier']: g['pdfs'] for g in groups}, {
            'H8246103': [], 'H8765432': [str(valid)], 'H3333333': [str(later_match)]})
        self.assertEqual({row['product_id']: row['hits'] for row in sheets}, {'0001': 2, '1003': 1})

        candidates, groups, sheets = search('B30', 'B30$')
        self.assertEqual([longer, excluded], candidates)
        self.assertEqual({'H8765432', 'H2222222', 'H3333333'}, {g['identifier'] for g in groups})
        self.assertEqual({row['product_id']: row['hits'] for row in sheets},
                         {'0001': 1, '1002': 1, '1003': 1})

        evidence = catalog.PartSearchEvidence(model.info['root'], 'AB30$/SS400$', '', False)
        group, = model.search(contains=evidence.contains, evidence=evidence)
        self.assertEqual(group['identifier'], 'H8246103')
        detail = evidence.detail(group['key'], 0)
        self.assertEqual({value for _, _, value in detail['matches']}, {'ab30', 'ss400'})
        self.assertEqual([], model.search(contains='B30$/後注'))
        self.assertEqual(['H2222222'], [g['identifier'] for g in model.search(contains='B30/後注')])

        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute('UPDATE parts SET name=?, search_text=? WHERE id=1',
                       ('Ｃ　ＡＢ', catalog.normalized('Ｃ　ＡＢ')))
        model = catalog.Catalog(self.database)
        self.assertNotIn('H8246103', {group['identifier'] for group in model.search(contains='Ａ＄')})
        self.assertIn('H8246103', {group['identifier'] for group in model.search(contains='Ａ')})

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
        for query in (halfwidth, fullwidth, 'ギヤ A-1', 'ぎや A-1', 'き\u3099や A-1'):
            group, = model.search(contains=f'"{query}"')
            self.assertEqual((group['name'], group['identifier'], group['material']), (fullwidth, 'U123', 'SS400'))
            self.assertEqual({o['product_id'] for o in group['occurrences']}, {'0001', '1003'})
            self.assertEqual({o['name'] for o in group['occurrences']}, {fullwidth})
            self.assertTrue(model.search_sheets(contains=f'"{query}"'))
            self.assertEqual(model.search(excludes=f'"{query}"', ids='0001', contains='SS400'), [])
        guide, = model.search(contains='ガイド')
        self.assertEqual(guide['name'], fullwidth)
        self.assertEqual(self.database.read_bytes(), original)

        paths = [self.root/'8246103 ｷﾞﾔ.pdf', self.root/'87654321 ギヤ.pdf',
                 self.root/'3333333 ぎや.pdf', self.root/'4444444 ぎやA.pdf']
        for query in ('ぎや$', 'ギヤ$', 'ｷﾞﾔ$'):
            candidates, matches = catalog.prepare_pdf_search(paths, contains=query)
            self.assertEqual(paths, candidates)
            self.assertEqual({str(path) for path in paths[:3]},
                             {value for files in matches.values() for value in files})
            candidates, matches = catalog.prepare_pdf_search(paths, contains='ぎや', excludes=query)
            self.assertEqual(paths[3:], candidates)
            self.assertEqual({'4444444': [str(paths[3])]}, matches)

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
        nested = folder + r'\ｻﾌﾞ A-1'
        path = nested + r'\0001_製品.xlsx'
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute('UPDATE workbooks SET folder=?,path=? WHERE id=1', (nested, path))
        choices = catalog.load_filter_choices(self.database)
        self.assertIn(nested, choices.folders)
        self.assertEqual(catalog.display_bom_folder(nested), r'テールスロープ\サブ　Ａ－１')
        self.assertEqual(catalog.display_bom_folder('平ﾎﾞﾃﾞｰ B-2'), '平ボデー　Ｂ－２')
        self.assertEqual(catalog.display_bom_folder('ヒップダウン（テールスロープ）'), 'テールスロープ')
        self.assertEqual(catalog.display_bom_folder('ヒップダウン'), 'ヒップダウン')
        model = catalog.Catalog(self.database)
        group, = model.search(folders=[folder], contains='SS400')
        self.assertEqual({o['folder'] for o in group['occurrences']}, {nested})
        self.assertEqual({o['path'] for o in group['occurrences']}, {str((self.root/'books').resolve()/path)})
        sheet, = model.search_sheets(folders=[folder])
        self.assertEqual(sheet['path'], path)

    def test_identifier_spacing_and_width_before_grouping_and_pdf_matching(self):
        variants = [
            (1, 'ＡＢ　０１２３４５６-7', '', 'SS400'),
            (2, 'AB 0123456-7', '', 'SS400'),
            (3, '', 'ＡＢ0123456-7', 'A5052'),
            (4, 'AB0123456-8', '', 'SS400'),
            (5, '１６ ００１２３', '', 'SS400'),
            (6, '', 'ＡＢ 100', 'SS400'),
            (7, '', 'AB100', 'SS400'),
        ]
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executemany("UPDATE parts SET number=?,pg=?,material=?,quantity=1,color='',search_text=? WHERE id=?",
                           [(part, pg, material, catalog.normalized('\0'.join((part, pg, material))), key)
                            for key, part, pg, material in variants])
        catalog_model = catalog.Catalog(self.database)
        pdf = self.root / '図面 ＡＢ０１２３４５６-７.pdf'
        groups = catalog.attach_pdfs(catalog_model.search(contains='AB0123456'), [pdf])
        by_key = {(group['identifier'], group['material']): group for group in groups}
        merged = by_key['AB0123456-7', 'SS400']
        self.assertEqual(len(merged['occurrences']), 2)
        self.assertEqual(merged['pdfs'], [str(pdf)])
        self.assertEqual(by_key['AB0123456-7', 'A5052']['pdfs'], [str(pdf)])
        self.assertEqual(by_key['AB0123456-8', 'SS400']['pdfs'], [])
        self.assertFalse(catalog_model.search(contains='1600123'))
        self.assertEqual(merged['keyword'], 'AB0123456-7')
        pg_pdf = self.root / 'AB100.pdf'
        pg_group, = catalog.attach_pdfs(catalog_model.search(contains='AB100'), [pg_pdf])
        self.assertEqual(len(pg_group['occurrences']), 2)
        self.assertEqual((pg_group['identifier'], pg_group['keyword'], pg_group['pdfs']),
                         ('AB100', 'AB100', [str(pg_pdf)]))

        legacy = deepcopy(merged)
        legacy.update(identifier='ＡＢ ０１２３４５６-7', keyword='old', key='legacy', selected=True)
        current = dict(merged, selected=False)
        path = self.root / 'identifier-stock.json'
        stock.save(path, [current, legacy])
        loaded, = stock.load(path)
        self.assertTrue(loaded['selected'])
        self.assertEqual((loaded['key'], loaded['identifier'], loaded['keyword'], loaded['pdfs']),
                         (merged['key'], 'AB0123456-7', 'AB0123456-7', [str(pdf)]))
        self.assertEqual(len(loaded['occurrences']), 2)

    def test_2b_finish_keeps_its_leading_digit_in_material_output(self):
        for material, expected in (
                ('SUS304 t2.02B', 'SUS304 t2.0 2B'),
                ('SUS304 t2.02 B', 'SUS304 t2.0 2B'),
                ('SUS304 t2.0 2B', 'SUS304 t2.0 2B'),
                ('SUS304 t2.02#600', 'SUS304 t2.02 #600')):
            self.assertEqual(space_after_thickness(material), expected)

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
