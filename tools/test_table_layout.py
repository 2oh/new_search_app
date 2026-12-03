"""Exercise extraction, resize, selection and reset with the pinned-header table."""
import asyncio
import inspect
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from flet.controls.base_control import BaseControl
from flet.messaging.protocol import configure_encode_object_for_msgpack
import msgpack
import pandas as pd
from test_ui_state import load


async def run(root):
    app = load('layout_app', root / 'main.py')
    helper = load('layout_helper', root / 'tools/frozen_selftest.py')
    encode = configure_encode_object_for_msgpack(BaseControl)

    class PackedConnection(helper.MemoryConnection):
        def send_message(self, message):
            # Serialization records the previous control tree for real incremental updates.
            msgpack.packb([message.action, message.body], default=encode, use_bin_type=True)

    with tempfile.TemporaryDirectory(prefix='table-layout-') as temp:
        cwd = Path.cwd()
        os.chdir(temp)
        session = helper.Session(PackedConnection())
        session.start_updates_scheduler()
        page = session.page
        msgpack.packb(session.get_page_patch(), default=encode, use_bin_type=True)
        token = helper._context_page.set(page)
        scope = {}
        profile = sys.getprofile()
        def capture(frame, event, arg):
            if event == 'return' and frame.f_code is app.main.__code__:
                scope.update(frame.f_locals)
        def current():
            return inspect.getclosurevars(scope['render_table_from_df']).nonlocals['current_df']
        try:
            sys.setprofile(capture)
            app.main(page)
            sys.setprofile(profile)
            table = scope['table']
            assert table.fixed_top_rows == 1
            assert table.data_row_height >= 72
            assert scope['table_area'].content.controls[1].content is table
            await scope['pick_excel_result']([SimpleNamespace(path=str(root / 'tools/fixtures/app_a_excel_test.xlsx'))])
            scope['sheet_dropdown'].value = '基本確認'
            await scope['on_extract_click'](None)
            df = pd.concat([current()] * 15, ignore_index=True)
            pdfs = sorted((root / 'tools/fixtures/pdfs').rglob('*.pdf'))
            assert len(pdfs) >= 2
            eligible = list(df.index[df['出力可否'] == '可'])
            df.loc[eligible[:2], '採用PDFパス'] = [str(path) for path in pdfs[:2]]
            df.at[eligible[0], '出力対象'] = True
            df.loc[0, '品名'] = '長い部品名称' * 40 + '\n結合相手'
            scope['render_table_from_df'](df)
            selection = current()['出力対象'].copy()
            for width in (1200, 1920, 1699, 1700, 1200):
                page.width = width
                scope['on_page_resize'](None)
                assert not scope['bom_preview'].panel.visible and scope['table_area'].visible
                assert len(table.columns) == 13
                assert len(table.rows) == len(df)
                assert all(len(row.cells) == len(table.columns) for row in table.rows)
                assert current()['出力対象'].equals(selection)
                assert table.min_width >= sum(c.fixed_width or 0 for c in table.columns)
                assert all(c.fixed_width is None or c.fixed_width >= 44 for c in table.columns)
                def walk(control):
                    yield control
                    for attr in ('content', 'controls', 'cells'):
                        value = getattr(control, attr, None)
                        for child in value if isinstance(value, list) else [value]:
                            if child is not None:
                                yield from walk(child)
                second_line = [c for c in walk(table.rows[0]) if getattr(c, 'value', None) == '結合相手']
                assert len(second_line) == 1 and second_line[0].no_wrap and second_line[0].max_lines == 1
            preview = scope['bom_preview']
            assert scope['table_header'].alignment == app.ft.MainAxisAlignment.END
            assert preview.listing.controls[:2] == [preview.hint_strip, preview.heading]
            assert preview.hint_strip.height == scope['table_area'].content.controls[0].height
            assert preview.panel.margin.top == preview.hint_strip.height
            hint_position = preview.hint_strip.content.controls[-2].content.controls[0]
            assert hint_position.content is preview.hint
            assert scope['table_header'].controls == scope['bom_actions']
            pdf_column = next(column for column in table.columns
                              if isinstance(column.label, app.ft.Row) and preview.button in column.label.controls)
            assert pdf_column.label.controls[0].value == '出力PDF'
            assert pdf_column.label.spacing == 14
            assert pdf_column.fixed_width is None
            headings = [''.join(control.value for control in walk(column.label)
                        if isinstance(control, app.ft.Text) and not control.value.isdigit())
                        for column in table.columns]
            assert headings == ['項番', '品名', '材料', '品番/PG名', '数量', 'セル色', '抽出対象',
                                '検索文字列', '共通', '複数候補', '出力PDF', '重複', '出力'], headings
            assert {column.label.value: column.fixed_width for column in table.columns
                    if isinstance(column.label, app.ft.Text) and column.label.value in ('品名', '材料')} == {
                        '品名': 180, '材料': 224}
            export_group = scope['bom_actions'][-1]
            assert export_group.controls == [scope['pdf_action_state']['export_button'], scope['result_csv_checkbox']]
            preview.key_target.focus = AsyncMock()
            preview.list.scroll_to = AsyncMock()
            await preview.button.on_click(None)
            assert preview.panel.visible and not scope['table_area'].visible
            assert scope['table_area'].is_isolated()
            assert scope['preview_focus_overlay'].visible and all(c.visible for c in scope['bom_actions'])
            assert scope['table_header'].disabled and preview.hint.visible
            assert preview.heading.height == table.heading_row_height
            assert preview.divider.control.visible
            original_width = preview.panel.width
            preview.divider.control.on_horizontal_drag_start(SimpleNamespace(global_position=SimpleNamespace(x=600)))
            await preview.divider.control.on_horizontal_drag_end(SimpleNamespace(global_position=SimpleNamespace(x=-500)))
            assert preview.panel.width > original_width
            assert preview.heading.content.controls[-2].width == 220
            assert preview.index == eligible[0]
            preview.divider.adjustment = 0
            preview.resize()
            preview_columns = preview.heading.content.controls
            assert [c.content.value for c in preview_columns[:-2]] == ['項番', '品名', '材料', '品番/PG名', '抽出対象']
            assert preview_columns[-1].content.value == '出力対象'
            pdf_heading = preview_columns[-2].content
            assert pdf_heading.controls[0].value == '出力PDF'
            assert pdf_heading.controls[0].weight == pdf_column.label.controls[0].weight == app.ft.FontWeight.BOLD
            assert pdf_heading.controls[0].size == pdf_column.label.controls[0].size
            assert all(column.content.weight == app.ft.FontWeight.BOLD for column in preview_columns if column.content is not pdf_heading)
            assert [(c.width, c.expand) for c in preview.hint_strip.content.controls] == [
                (c.width, c.expand) for c in preview_columns]
            assert pdf_heading.controls[1] is preview.close_button and pdf_heading.spacing == 14
            assert hint_position.left == pdf_heading.controls[0].width + pdf_heading.spacing
            assert preview.list.controls[0].content.controls[1].content.value == current().at[0, '品名']
            assert preview.index == eligible[0] and len(preview.list.controls) == len(df)
            preview_rows = tuple(preview.list.controls)
            output_checkbox = scope['output_checkboxes'][eligible[1]]
            assert 'Esc 閉じる' in preview.hint.value and 'Enter チェックを切り替え' in preview.hint.value
            await preview.load()
            assert preview.image.visible and Path(preview.image.src).is_file()
            await page.on_keyboard_event(SimpleNamespace(key='ArrowDown'))
            assert preview.index == eligible[0] + 1
            with patch.object(preview.key_repeat, 'move', new_callable=AsyncMock) as repeated:
                holding = iter([True, False])
                await preview.key_repeat.run(SimpleNamespace(key='ArrowDown'),
                                             preview.key_repeat.sequence, lambda: next(holding))
                repeated.assert_awaited_once()
            await preview.list.controls[eligible[1]].on_click(None)
            assert preview.index == eligible[1]
            key, checkbox = preview.checkboxes[eligible[1]]
            row = preview.list.controls[eligible[1]].content
            assert row.controls[-1].content is checkbox and row.controls[-1].alignment == app.ft.Alignment.CENTER
            assert row.controls[-2].content.controls[1].value == pdfs[1].name
            await page.on_keyboard_event(SimpleNamespace(key='Enter'))
            assert current()['出力対象'].equals(selection)
            preview.key_target.on_focus(None)
            await page.on_keyboard_event(SimpleNamespace(key='Enter'))
            assert bool(current().at[key, '出力対象']) is not bool(selection.loc[key])
            assert checkbox.value == bool(current().at[key, '出力対象'])
            checkbox.value = not checkbox.value
            await checkbox.on_change(SimpleNamespace(control=checkbox))
            assert current()['出力対象'].equals(selection)
            await page.on_keyboard_event(SimpleNamespace(key='NumpadEnter'))
            expected = selection.copy()
            expected.loc[key] = not bool(expected.loc[key])
            index_without_pdf = next(i for i, path in enumerate(preview.paths) if not path)
            await preview.select(index_without_pdf)
            await page.on_keyboard_event(SimpleNamespace(key='NumpadEnter'))
            assert current()['出力対象'].equals(expected)
            await page.on_keyboard_event(SimpleNamespace(key='Escape'))
            assert not preview.panel.visible and scope['table_area'].visible
            assert not scope['table_area'].is_isolated()
            assert not preview.divider.control.visible
            assert not scope['preview_focus_overlay'].visible and all(c.visible for c in scope['bom_actions'])
            assert not scope['table_header'].disabled and not preview.hint.visible
            assert current()['出力対象'].equals(expected)
            assert scope['output_checkboxes'][key].value == bool(expected.loc[key])
            assert scope['output_checkboxes'][key] is output_checkbox
            with patch.object(preview, 'prepare_rows', wraps=preview.prepare_rows) as prepare_rows:
                for _ in range(5):
                    await preview.button.on_click(None)
                    assert preview.index == eligible[0]
                    assert all(row is cached for row, cached in zip(preview.list.controls, preview_rows, strict=True))
                    assert preview.checkboxes[eligible[1]][1].value == bool(expected.loc[key])
                    await preview.close_button.on_click(None)
                    assert not preview.panel.visible
                prepare_rows.assert_not_called()
            box = scope['output_checkboxes'][0]
            box.value = False
            box.on_change(SimpleNamespace(control=box))
            assert not bool(current().at[0, '出力対象'])
            assert preview.source is None
            await preview.button.on_click(None)
            assert preview.source is current() and preview.list.controls[0] is not preview_rows[0]
            scope['reset_extract_view']()
            assert not table.rows and len(table.columns) == 1
            assert table.min_width == 240 and scope['table_area'].expand
            assert not scope['bom_preview'].panel.visible
            assert preview.source is None and not preview.list.controls
            print('PASS: BOM columns and toolbar, PDF preview row navigation and Enter, Esc, selection persistence, reset')
        finally:
            sys.setprofile(profile)
            session.close()
            helper._context_page.reset(token)
            os.chdir(cwd)


if __name__ == '__main__':
    asyncio.run(run(Path(sys.argv[1] if len(sys.argv) > 1 else '.').resolve()))
