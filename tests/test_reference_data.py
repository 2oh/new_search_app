import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import pdf_catalog
import specification_catalog
from reference_data import PublicationCheck, ReferenceData
from tools.composite_demo import select_demo


class ReferenceTests(unittest.IsolatedAsyncioTestCase):
    def test_publication_states_and_persistent_sample(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = select_demo(root)
            stock = first/'part_stock.json'
            stock.write_text('preserve me')
            assert select_demo(root) == first
            assert stock.read_text() == 'preserve me'
            publication = first/'配信元'
            local = first/'local.pdf.sqlite'
            checker = PublicationCheck()
            assert checker.inspect(publication, local, 'pdf')['state'] == 'pending'
            pdf_catalog.sync(publication, local)
            assert checker.inspect(publication, local, 'pdf')['state'] == 'current'
            assert checker.inspect(publication, local, 'pdf')['root'] == pdf_catalog.metadata(local)['root']
            import composite_catalog
            bom = first/'local.bom.sqlite'
            composite_catalog.sync(publication, bom)
            assert checker.inspect(publication, bom, 'bom')['root'] == composite_catalog.metadata(bom)['root']
            spec = first/'local.specification.sqlite'
            assert checker.inspect(root, spec, 'specification')['state'] == 'not_published'
            assert checker.inspect(publication, spec, 'specification')['state'] == 'pending'
            assert specification_catalog.sync(publication, spec)
            assert checker.inspect(publication, spec, 'specification')['count'] == 3
            assert checker.inspect(publication, spec, 'specification')['state'] == 'current'
            with patch('reference_data.pdf_catalog.digest', side_effect=AssertionError('rehashed unchanged DB')):
                assert checker.inspect(publication, local, 'pdf')['state'] == 'current'
            before = local.read_bytes()
            manifest = json.loads((publication/'pdf-latest.json').read_text())
            manifest['sha256'] = 'a'*64
            pdf_catalog.save_json(publication/'pdf-latest.json', manifest)
            assert checker.inspect(publication, local, 'pdf')['state'] == 'pending'
            assert local.read_bytes() == before
            assert checker.inspect(root/'offline', local, 'pdf')['state'] == 'unknown'
            assert checker.inspect(root/'offline', local, 'pdf')['count'] == 22
            second = select_demo(root,new=True)
            assert second != first and stock.read_text() == 'preserve me'
            assert select_demo(root) == second

    async def test_button_states_and_stale_path_response(self):
        import flet as ft
        page = SimpleNamespace(update=lambda: None)
        normal = SimpleNamespace(sync_button=ft.Button('取得'), busy=lambda:False,
            publish_field=SimpleNamespace(value='first'), index_database='pdf')
        composite = SimpleNamespace(database='bom', specification_database='specification')
        panel = ReferenceData(page,normal,composite,None)
        current = dict(state='current',updated='',root='図面フォルダ',count=3,error='')
        panel.states = [dict(current),dict(current, root='構成部品表フォルダ'),
                        dict(current, root='', state='not_published')]
        panel.render()
        assert [text.tooltip for text in panel.texts] == [
            '索引DB作成元：図面フォルダ', '索引DB作成元：構成部品表フォルダ', '索引DB作成元：未取得']
        target = panel.reference_labels[1]
        target.on_hover(SimpleNamespace(control=target, data=True))
        assert panel.texts[1].color == ft.Colors.PRIMARY
        target.on_hover(SimpleNamespace(control=target, data=False))
        assert panel.texts[1].color is None
        assert normal.sync_button.disabled
        panel.states[2]['state']='pending'
        panel.render()
        assert not normal.sync_button.disabled
        panel.states[2]['state']='not_published'
        panel.states[1]['state']='pending'
        panel.render()
        assert not normal.sync_button.disabled
        panel.set_mode('構成部品表')
        pdf_row, bom_row, specification_row = panel.rows
        assert specification_row.controls[0].value == '旧車両仕様：'
        assert [row for row in panel.view.controls[1:] if row.visible] == [bom_row, pdf_row]
        assert panel.texts[1].value == '原本直接参照'
        assert panel.status[1].value == '選択したExcelを直接読み込む'
        assert panel.texts[0].tooltip == '索引DB作成元：図面フォルダ'
        assert panel.texts[1].tooltip is None
        target.on_hover(SimpleNamespace(control=target, data=True))
        assert panel.texts[1].color is None
        panel.set_mode('複合')
        assert [row for row in panel.view.controls[1:] if row.visible] == [bom_row, specification_row, pdf_row]
        assert panel.texts[1].tooltip == '索引DB作成元：構成部品表フォルダ'
        assert panel.status[1].value == '未取込配信データがあります（全3件）'
        panel.set_mode('PDFファイル名')
        assert [row for row in panel.view.controls[1:] if row.visible] == [pdf_row]
        assert panel.texts[0].tooltip == '索引DB作成元：図面フォルダ'
        assert panel.status[0].value == '最新の配信データを取込済（全3件）'
        panel.invalidate()
        assert not normal.sync_button.disabled
        def inspect(*args):
            normal.publish_field.value='second'
            return dict(current)
        with patch.object(panel.checker,'inspect',side_effect=inspect):
            await panel.refresh()
        assert all(s['state']=='unknown' for s in panel.states)
