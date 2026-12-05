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
    from preview_layout import PREPARING_PREVIEW
    helper = load('layout_helper', root / 'tools/frozen_selftest.py')
    encode = configure_encode_object_for_msgpack(BaseControl)
    packets = []

    class PackedConnection(helper.MemoryConnection):
        def send_message(self, message):
            # Serialization records the previous control tree for real incremental updates.
            packets.append(msgpack.packb([message.action, message.body], default=encode, use_bin_type=True))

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
            scope['composite_mode'].query.focus = AsyncMock()
            assert scope['header_gestures'].on_tap is scope['refocus_preview_after_header_click']
            table = scope['table']
            assert table.fixed_top_rows == 1
            assert table.data_row_height >= 72
            assert scope['table_area'].content.controls[1].content is table
            await scope['pick_excel_result']([SimpleNamespace(path=str(root / 'tools/fixtures/app_a_excel_test.xlsx'))])
            scope['sheet_dropdown'].value = '基本確認'
            await scope['on_extract_click'](None)
            df = pd.concat([current()] * 15, ignore_index=True)
            pdfs = sorted((root / 'tools/fixtures/pdfs').rglob('*.pdf'))
            assert len(pdfs) >= 3
            eligible = list(df.index[df['出力可否'] == '可'])
            df.loc[eligible[:2], '採用PDFパス'] = [str(path) for path in pdfs[:2]]
            candidate_key = eligible[1]
            duplicate_key = eligible[2]
            df.at[duplicate_key, '採用PDFパス'] = str(pdfs[1])
            df.at[candidate_key, '候補状態'] = '手動採用'
            df.at[candidate_key, '候補PDFパス一覧'] = [str(path) for path in pdfs[1:]]
            df.at[eligible[0], '出力対象'] = True
            df.loc[0, '品名'] = '長い部品名称' * 40 + '\n結合相手'
            df = scope['apply_duplicate_output_defaults'](scope['update_adopted_pdf_duplicate_info'](df))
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
            hint_position = preview.hint_strip.content.controls[-3].content.controls[0]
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
            assert {name for name, column in zip(headings, table.columns) if column.fixed_width is None} == {
                '品名', '材料', '出力PDF'}
            columns_by_name = dict(zip(headings, table.columns))
            assert columns_by_name['品番/PG名'].fixed_width == 137
            assert columns_by_name['材料'].size.name == 'S'
            assert columns_by_name['品名'].size.name == 'M'
            assert columns_by_name['出力PDF'].size.name == 'L'
            former_total = 1.2 + 0.67 + 1.2
            updated_total = 1 + table.sm_ratio + table.lm_ratio
            assert abs(1 / updated_total - 1.2 / former_total) < 1e-6
            assert abs(table.sm_ratio / updated_total - 0.67 * 0.8 / former_total) < 1e-6
            assert abs(table.lm_ratio / updated_total - (1.2 + 0.67 * 0.2) / former_total) < 1e-6
            export_group = scope['bom_actions'][-1]
            assert export_group.controls == [scope['pdf_action_state']['export_button'], scope['result_csv_checkbox']]
            preview.key_target.focus = AsyncMock()
            preview.list.scroll_to = AsyncMock()
            packets.clear()
            with patch.object(preview, 'prepare_rows', wraps=preview.prepare_rows) as prepare_rows:
                opening = asyncio.create_task(preview.button.on_click(None))
                await asyncio.sleep(0)
                assert preview.button.disabled and preview.button.content == PREPARING_PREVIEW
                assert PREPARING_PREVIEW.encode() in packets[0]
                assert len(packets[0]) < 256
                prepare_rows.assert_not_called()
                await preview.button.on_click(None)
                await opening
                prepare_rows.assert_called_once()
            first_payload = max(map(len, packets))
            reopen_payloads = []
            assert '長い部品名称'.encode() in b''.join(packets)
            assert not preview.button.disabled
            assert preview.panel.visible and not scope['table_area'].visible
            assert app.PDF_PREVIEW_DPI == 180
            assert preview.list.item_extent == table.data_row_height
            assert all(row.height == table.data_row_height for row in preview.list.controls)
            assert scope['table_area'].is_isolated()
            assert scope['header_gestures'].on_tap and all(c.visible for c in scope['bom_actions'])
            assert scope['mode_form'].disabled and scope['data_settings_button'].disabled
            assert scope['data_sync_control'].disabled and not scope['reference_actions'].disabled
            exit_button = scope['exit_button']
            assert not exit_button.disabled and not scope['mode_row'].disabled
            with patch.object(page.window, 'close', new_callable=AsyncMock) as close_window:
                await exit_button.on_click(None)
                close_window.assert_awaited_once()
            assert scope['table_header'].disabled and preview.hint.visible
            assert preview.heading.height == table.heading_row_height
            assert preview.divider.control.visible
            original_width = preview.panel.width
            preview.divider.control.on_horizontal_drag_start(SimpleNamespace(global_position=SimpleNamespace(x=600)))
            await preview.divider.control.on_horizontal_drag_end(SimpleNamespace(global_position=SimpleNamespace(x=-500)))
            assert preview.panel.width > original_width
            assert preview.heading.content.controls[-3].width == 220
            assert preview.index == eligible[0]
            preview.divider.adjustment = 0
            preview.resize()
            preview_columns = preview.heading.content.controls
            assert [c.content.value for c in preview_columns[:-3]] == [
                '項番', '品名', '材料', '品番/PG名', '抽出対象', '複数候補']
            assert preview_columns[-2].content.value == '重複'
            assert preview_columns[-1].content.value == '出力対象'
            pdf_heading = preview_columns[-3].content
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
            assert row.controls[-3].content.controls[1].value == pdfs[1].name
            assert row.controls[-2].content.value == '1件目'
            assert preview.list.controls[duplicate_key].content.controls[-2].content.value == '2件目→'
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
            assert scope['header_gestures'].on_tap and all(c.visible for c in scope['bom_actions'])
            assert not scope['data_sync_control'].disabled and not scope['data_settings_button'].disabled
            assert not scope['table_header'].disabled and not preview.hint.visible
            assert current()['出力対象'].equals(expected)
            assert scope['output_checkboxes'][key].value == bool(expected.loc[key])
            assert scope['output_checkboxes'][key] is output_checkbox
            with patch.object(preview, 'prepare_rows', wraps=preview.prepare_rows) as prepare_rows:
                for _ in range(5):
                    packets.clear()
                    await preview.button.on_click(None)
                    assert preview.index == eligible[0]
                    assert all(row is cached for row, cached in zip(preview.list.controls, preview_rows, strict=True))
                    assert PREPARING_PREVIEW.encode() in packets[0]
                    assert '長い部品名称'.encode() not in b''.join(packets)
                    assert max(map(len, packets)) < first_payload / 10
                    reopen_payloads.append(max(map(len, packets)))
                    assert preview.checkboxes[eligible[1]][1].value == bool(expected.loc[key])
                    await preview.close_button.on_click(None)
                    assert not preview.panel.visible
                    assert preview.listing.is_isolated() and tuple(preview.list.controls) == preview_rows
                prepare_rows.assert_not_called()
            packets.clear()
            with patch.object(preview, 'prepare_rows', side_effect=AssertionError('cancelled request prepared rows')):
                opening = asyncio.create_task(preview.button.on_click(None))
                await asyncio.sleep(0)
                await page.on_keyboard_event(SimpleNamespace(key='Escape'))
                await opening
            assert not preview.panel.visible and not preview.button.disabled
            assert preview.button.content == 'PDFプレビューを表示'
            box = scope['output_checkboxes'][0]
            box.value = False
            box.on_change(SimpleNamespace(control=box))
            assert not bool(current().at[0, '出力対象'])
            assert preview.source is None
            with patch.object(preview, 'prepare_rows', side_effect=ValueError('fixture')):
                await preview.button.on_click(None)
            assert not preview.panel.visible and not preview.button.disabled
            assert 'fixture' in scope['message'].value
            packets.clear()
            await preview.button.on_click(None)
            assert preview.source is current() and preview.list.controls[0] is not preview_rows[0]
            assert '長い部品名称'.encode() in b''.join(packets)
            candidate_button = preview.list.controls[candidate_key].content.controls[-4].content
            assert candidate_button.content == '選択'
            candidate_button.on_click(None)
            dialog = next(dialog for dialog in page._dialogs.controls
                          if dialog.open and isinstance(dialog, app.ft.AlertDialog))
            assert dialog.title.value == 'PDF候補を選択'
            assert preview.candidate_dialog_open and not preview.can_navigate()
            await page.on_keyboard_event(SimpleNamespace(key='Escape'))
            assert preview.panel.visible
            radios = next(control for control in walk(dialog.content) if isinstance(control, app.ft.RadioGroup))
            radios.value = '__NO_ADOPTED_PDF__'
            radios.on_change(SimpleNamespace(control=radios))
            assert not current().at[candidate_key, '採用PDFパス']
            assert not current().at[candidate_key, '出力対象']
            radios.value = str(pdfs[2])
            radios.on_change(SimpleNamespace(control=radios))
            ok = next(control for control in walk(dialog.content)
                      if isinstance(control, app.ft.Button) and control.content == 'OK')
            with patch.object(page, 'run_task') as run_task:
                ok.on_click(None)
                run_task.assert_called_once()
                callback, *args = run_task.call_args.args
            await callback(*args)
            assert not dialog.open and preview.can_navigate()
            assert preview.index == candidate_key and preview.paths[candidate_key] == str(pdfs[2])
            assert all(not preview.list.controls[i].content.controls[-2].content.value
                       for i in (candidate_key, duplicate_key))
            assert current().at[candidate_key, '採用PDFパス'] == str(pdfs[2])
            assert current().at[candidate_key, '出力対象']
            for _ in range(50):
                if preview.image.visible and preview.label.value == pdfs[2].name:
                    break
                await asyncio.sleep(.02)
            assert preview.image.visible and preview.label.value == pdfs[2].name
            await preview.close_button.on_click(None)
            assert any(getattr(control, 'value', None) == pdfs[2].name for control in walk(table.rows[candidate_key]))
            scope['reset_extract_view']()
            assert not table.rows and len(table.columns) == 1
            assert table.min_width == 240 and scope['table_area'].expand
            assert not scope['bom_preview'].panel.visible
            assert preview.source is None and not preview.list.controls
            assert not preview.listing.visible
            normal = scope['normal_mode']
            normal.query.focus = AsyncMock()
            for first_mode, second_mode, mode, button_name, prepare_name in (
                ('PDFファイル名', '複合', normal, 'preview_button', 'build_preview_rows'),
                ('複合', '構成部品表', scope['composite_mode'], 'preview_button', 'resize_rows'),
            ):
                scope['mode_dropdown'].value = first_mode
                scope['on_mode_change'](None)
                if first_mode == 'PDFファイル名':
                    mode.results = [dict(path=str(pdfs[0]), modified=None, available=True)]
                    mode.render()
                    page.update()
                button = getattr(mode, button_name)
                packets.clear()
                with patch.object(mode, prepare_name, wraps=getattr(mode, prepare_name)) as prepare:
                    opening = asyncio.create_task(button.on_click(None))
                    await asyncio.sleep(0)
                    assert button.disabled and button.content == PREPARING_PREVIEW
                    assert PREPARING_PREVIEW.encode() in packets[0] and len(packets[0]) < 256
                    prepare.assert_not_called()
                    await button.on_click(None)
                    await page.on_keyboard_event(SimpleNamespace(key='Escape'))
                    await opening
                    prepare.assert_not_called()
                    assert not mode.preview_panel.visible and not button.disabled
                opening = asyncio.create_task(button.on_click(None))
                await asyncio.sleep(0)
                scope['mode_dropdown'].value = second_mode
                scope['on_mode_change'](None)
                await opening
                assert not mode.preview_panel.visible and not button.disabled
                assert button.content == 'PDFプレビューを表示'
            print(f'PASS: largest BOM patch ({len(df)} rows) first {first_payload:,} bytes, '
                  f'unchanged reopen {min(reopen_payloads):,}-{max(reopen_payloads):,} bytes')
            print('PASS: early feedback, duplicate clicks, Escape, errors and mode changes')
            print('PASS: BOM columns, candidate selection in PDF preview, navigation, Enter, Esc, selection persistence and reset')
        finally:
            sys.setprofile(profile)
            session.close()
            helper._context_page.reset(token)
            os.chdir(cwd)


if __name__ == '__main__':
    asyncio.run(run(Path(sys.argv[1] if len(sys.argv) > 1 else '.').resolve()))
