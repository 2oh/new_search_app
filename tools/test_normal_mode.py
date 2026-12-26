"""Search, persistence, interactions, PDF output and BOM isolation regression."""
import asyncio
import inspect
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import flet as ft

from test_ui_state import load


async def check_folder_name_filter(normal, pdf_catalog, pdfs):
    mixed_name = 'ｶﾞｲﾄﾞ ＤＥＦ１２３'
    mixed_path = f'親/{mixed_name}/drawing.pdf'
    matches = pdf_catalog.FolderMatches(pdfs, {
        (): [('root.pdf', 1)],
        ('親', 'Parts ABC'): [('親/Parts ABC/drawing.pdf', 1)],
        ('親', 'Other'): [('親/Other/drawing.pdf', 1)],
        ('親', mixed_name): [(mixed_path, 1)],
        ('親', 'グループ2'): [('親/グループ2/drawing.pdf', 1)],
        ('別', '保管'): [('別/保管/drawing.pdf', 1)],
    })
    normal.folder_selection = {('別', '保管')}
    old_results = normal.results
    search_condition = (normal.query.value, normal.exclude.value, normal.filtered_count)
    with patch.object(normal, 'scan_folders', new_callable=AsyncMock, return_value=matches):
        await normal.choose_folders()
    folders = normal.folder_filter
    search = folders.dialog.content.controls[1]

    def filter_names(value):
        search.value = value
        search.on_change(SimpleNamespace(control=search))

    def labels():
        return [row.controls[3].value for row in folders.listing.controls]

    assert folders.dialog.content.height > min(800, max(260, (normal.page.height or 900) - 200))
    assert labels() == ['（検索先直下）', '別', '保管', '親']
    filter_names('　ａＢｃ　')
    assert labels() == ['親', 'Parts ABC']
    assert folders.draft == {('別', '保管')}
    assert folders.count_label.value == '対象 1件'
    checkbox = folders.listing.controls[1].controls[2]
    checkbox.value = True
    checkbox.on_change(SimpleNamespace(control=checkbox))
    assert folders.draft == {('別', '保管'), ('親', 'Parts ABC')}
    assert folders.count_label.value == '対象 2件'
    filter_names('ｸﾞﾙｰﾌﾟ２')
    assert labels() == ['親', 'グループ2']
    filter_names('ガイド def123')
    assert labels() == ['親', mixed_name]
    match_row = folders.listing.controls[1]
    assert match_row.controls[3].tooltip == f'親 / {mixed_name}'
    checkbox = match_row.controls[2]
    checkbox.value = True
    checkbox.on_change(SimpleNamespace(control=checkbox))
    assert matches.count({('親', mixed_name)}) == 1
    assert Path(matches.results({('親', mixed_name)}, 1)[1][0]['path']) == pdfs / mixed_path
    assert folders.count_label.value == '対象 3件'
    filter_names('no folder')
    assert folders.listing.controls[0].value == '該当するフォルダがありません'
    assert folders.count_label.value == '対象 3件'
    filter_names('')
    assert labels() == ['（検索先直下）', '別', '保管', '親']
    assert folders.listing.controls[2].controls[2].value
    filter_names('abc')
    folders.apply_button.on_click(None)
    assert not folders.is_open
    assert normal.folder_selection == {('別', '保管'), ('親', 'Parts ABC'), ('親', mixed_name)}
    assert normal.results is old_results
    assert (normal.query.value, normal.exclude.value, normal.filtered_count) == search_condition


async def check_preview_links(normal):
    current_index = normal.preview_index
    target = (current_index + 1) % len(normal.preview_rows)
    assert target != current_index
    row = normal.preview_rows[target]
    path_column, name_column = row.content.controls[1:3]
    path_link = path_column.content.spans[0]
    name_link = name_column.content.spans[0]
    path = normal.preview_paths[target]

    assert path_link.style is None and name_link.style is None
    assert path_column.content.color is None
    assert name_column.content.color == ft.Colors.PRIMARY

    with patch.object(normal, 'open_pdf', new_callable=AsyncMock) as launch:
        await path_link.on_click(None)
        launch.assert_awaited_once_with(path, True)
        assert normal.preview_index == current_index
        launch.reset_mock()
        await name_link.on_click(None)
        launch.assert_awaited_once_with(path, False)
        assert normal.preview_index == current_index
        launch.reset_mock()
        await row.on_click(None)
        launch.assert_not_awaited()
        assert normal.preview_index == target
        await normal.preview_at(current_index)


async def check_result_limit(normal, page, session, pdf_catalog, pdfs):
    batch = pdfs / 'batch'
    batch.mkdir()
    drawing = (pdfs / 'F123 AL.pdf').read_bytes()
    for index in range(500):
        (batch / f'LIMIT46-{index:03}.pdf').write_bytes(drawing)
    (pdfs / 'LIMIT46-extra.pdf').write_bytes(drawing)
    pdf_catalog.ingest(pdfs, normal.index_database)
    elapsed = {}

    async def search(label):
        started = perf_counter()
        await normal.search()
        session.get_page_patch()
        elapsed[label] = perf_counter() - started

    normal.query.value = 'LIMIT46-'
    await search('501件の検索')
    assert normal.filtered_count == normal.match_count == 501
    assert not normal.results and not normal.result_table.rows and not normal.preview_panel.visible
    assert normal.message.value == '検索結果が500件を超えました（対象501件）。条件を絞ってください'
    await normal.choose_folders()
    folders = normal.folder_filter
    assert folders.is_open and folders.count_label.value == '対象 501件'
    row = next(row for row in folders.listing.controls if row.controls[3].value == 'batch')
    checkbox = row.controls[2]
    checkbox.value = True
    checkbox.on_change(SimpleNamespace(control=checkbox))
    assert folders.count_label.value == '対象 500件'
    folders.apply_button.on_click(None)
    assert normal.folder_selection == {('batch',)} and not folders.is_open and not normal.results
    await search('500件の検索とプレビュー')
    assert normal.filtered_count == len(normal.results) == len(normal.result_table.rows) == 500
    assert normal.preview_panel.visible and len(normal.preview_rows) == 500
    assert normal.preview_index == 0 and normal.preview_focused
    assert normal.preview_paths[0] == normal.results[0]['path']
    await check_preview_links(normal)
    started = perf_counter()
    await page.on_keyboard_event(SimpleNamespace(key='Arrow Down'))
    await page.on_keyboard_event(SimpleNamespace(key='Enter'))
    assert normal.preview_index == 1 and len(normal.selection) == 1
    for _ in range(100):
        if normal.image.visible and normal.preview_label.value == Path(normal.preview_paths[1]).name:
            break
        await asyncio.sleep(0.02)
    assert normal.image.visible and normal.preview_label.value == Path(normal.preview_paths[1]).name
    elapsed['下キー・Enterと描画'] = perf_counter() - started
    await page.on_keyboard_event(SimpleNamespace(key='Escape'))
    assert not normal.preview_panel.visible and normal.tab_content.visible

    def click(label, control, expected):
        started = perf_counter()
        control.on_click(None)
        session.get_page_patch()
        elapsed[label] = perf_counter() - started
        assert len(normal.selection) == expected
        assert sum(checkbox.value for checkbox in normal.selection_boxes[False].values()) == expected

    select_all, deselect_all, invert, add = normal.result_actions.controls
    click('全選択', select_all, 500)
    click('全解除', deselect_all, 0)
    click('選択を反転', invert, 500)
    started = perf_counter()
    await add.on_click(None)
    session.get_page_patch()
    elapsed['500件をストック追加'] = perf_counter() - started
    assert len(normal.items) == 500 and normal.store.load() == normal.items
    assert all(checkbox.disabled for checkbox in normal.selection_boxes[False].values())
    normal.clear_conditions()
    normal.query.value = 'LIMIT46-extra'
    await search('1件の再検索')
    assert normal.filtered_count == len(normal.results) == 1 and len(normal.items) == 500
    assert normal.preview_panel.visible and normal.preview_index == 0 and not normal.selection
    print('PASS: PDF filename 500/501, folder filter, 500 rows, automatic preview, keyboard, selection, stock, re-search')
    print('PDF filename headless timings: ' + ', '.join(f'{label} {duration:.3f}s' for label, duration in elapsed.items()))


async def run(root):
    app = load('normal_test_app', root / 'main.py')
    helper = load('normal_helper', root / 'tools/frozen_selftest.py')
    import normal_search as logic
    import pdf_catalog
    assert logic.parse_search_query('Ｆ123 ss400 "MAIN BRACKET"') == ['f123', 'ss400', 'main bracket']
    assert logic.parse_search_query('err / pp ') == ['err ', ' pp ']
    assert logic.parse_search_query('err pp') == ['err', 'pp']
    assert logic.parse_search_query('"err " " pp "') == ['err ', ' pp ']
    assert logic.parse_search_query('"a/b" c') == ['a/b', 'c']
    assert logic.parse_search_query('  / "" ') == []
    ordered = [Path('b') / 'A.pdf', Path('a') / 'oldAB.pdf', Path('a') / 'newBA.pdf']
    with patch.object(logic, 'file_info', side_effect=lambda p: {
            'path': p, 'modified': 10 if 'old' in p else 20, 'available': True}):
        matches = logic.search_files(['a', 'b'], ordered)
    assert [Path(i['path']).name for i in matches] == ['newBA.pdf', 'oldAB.pdf']
    with patch.object(logic, 'file_info', side_effect=lambda p: {
            'path': p, 'modified': 999 if Path(p).parent.name == 'b' else 1, 'available': True}):
        matches = logic.search_files(['a'], ordered)
    assert [Path(i['path']).parent.name for i in matches] == ['a', 'a', 'b']
    try:
        logic.parse_search_query('"open')
        raise AssertionError('unclosed quote accepted')
    except ValueError:
        pass
    with tempfile.TemporaryDirectory(prefix='normal-mode-test-') as temp:
        previous = Path.cwd()
        os.chdir(temp)
        try:
            pdfs = Path(temp) / 'pdfs'
            pdfs.mkdir()
            (pdfs / 'nested').mkdir()
            for name, label in [('F123 SS400 MAIN BRACKET.pdf', 'first'), ('nested/F123 SS400.PDF', 'second'), ('F123 AL.pdf', 'third')]:
                with helper.fitz.open() as doc:
                    doc.new_page().insert_text((72, 72), label)
                    doc.save(pdfs / name)
            store = logic.StackStore('failure.json')
            entries = logic.add_to_stack([], [str(pdfs / 'F123 AL.pdf')]*2)
            assert len(entries) == 1
            store.save(entries)
            with patch('normal_search.os.replace', side_effect=OSError('disk failure')):
                try:
                    store.save([])
                except OSError:
                    pass
            assert store.load() == entries
            assert not list(Path('.').glob('failure.json.*.tmp'))
            session = helper.Session(helper.MemoryConnection())
            session.start_updates_scheduler()
            page = session.page
            session.get_page_patch()
            token = helper._context_page.set(page)
            scope = {}
            old_profile = sys.getprofile()
            def capture(frame, event, arg):
                if event == 'return' and frame.f_code is app.main.__code__:
                    scope.update(frame.f_locals)
            try:
                sys.setprofile(capture)
                app.main(page)
                sys.setprofile(old_profile)
                normal = scope['normal_mode']
                normal.index_database = Path(temp) / 'local-pdf.sqlite'
                normal.refresh_index_label()
                assert normal.search_controls.controls[0].controls == [normal.query]
                assert normal.search_controls.controls[1].controls == [normal.exclude]
                assert len(normal.search_controls.controls) == 2
                assert normal.tab_content.controls[1].bgcolor is None
                assert isinstance(normal.tab_content, app.ft.Stack)
                assert normal.clear_button not in normal.search_controls.controls
                assert normal.tabs.length == 2
                normal.query.value = 'abc'
                normal.caret_end()
                assert normal.query.selection.base_offset == normal.query.selection.extent_offset == 3
                composite = scope['composite_mode']
                composite.query.focus = AsyncMock()
                assert normal.query.hint_text == composite.query.hint_text == '空白区切りでAND検索（例："ab c"）'
                assert normal.exclude.hint_text == composite.exclude.hint_text == '空白区切り・いずれか一致で除外'
                assert normal.query.label == composite.query.label == '検索文字列'
                assert normal.query.tooltip.message == composite.query.tooltip.message
                assert normal.exclude.tooltip.message == composite.exclude.tooltip.message
                assert normal.query.tooltip.message.splitlines() == [
                    '空白で区切り（例：Ａ Ｂ Ｃ）、ＡＢＣ全てを含むものを検索します。語順は問いません。',
                    '空白を含む語は " " で囲みます（例："ab c"）。',
                    '',
                    '語末に $ または ＄ を付けると、項目の末尾に一致する場合だけ対象になります。'
                    '末尾の空白は無視し、PDF名は拡張子を除いて照合します。',
                ]
                assert normal.exclude.tooltip.message.splitlines() == [
                    '空白で区切り（例：Ａ Ｂ Ｃ）、ＡＢＣのいずれかを含むものを除外します。',
                    '空白を含む語は " " で囲みます（例："ab c"）。',
                    '',
                    '語末に $ または ＄ を付けると、項目の末尾に一致する場合だけ対象になります。'
                    '末尾の空白は無視し、PDF名は拡張子を除いて照合します。',
                ]
                for field in (normal.query, normal.exclude, composite.query, composite.exclude):
                    assert field.tooltip.tap_to_dismiss is False
                    assert field.tooltip.wait_duration.milliseconds == 800
                    assert field.tooltip.text_style.size == 16
                    assert field.on_selection_change is not None
                for field in (normal.query, normal.exclude):
                    assert field.on_click == normal.record_search_input and field.always_call_on_tap
                assert composite.query.on_click is None and composite.exclude.on_click is None
                assert not page.overlay
                normal.focus = AsyncMock()
                normal.query.value = 'F123'
                await normal.search()
                assert '未取得' in scope['message'].value and not normal.results
                source_database = Path(temp) / 'update.sqlite'
                publication = Path(temp) / 'publication'
                pdf_catalog.ingest(pdfs, source_database)
                pdf_catalog.publish(source_database, publication)
                normal.publish_field.value = str(publication)
                with patch.object(normal.publish_picker, 'get_directory_path', new_callable=AsyncMock, return_value=None) as picker:
                    await normal.pick_publish()
                    picker.assert_awaited_once_with(initial_directory=str(publication))
                scope['theme_picker'].value = 'light'
                scope['change_theme'](None)
                assert json.loads(Path('config.json').read_text(encoding='utf-8'))['theme_mode'] == 'light'
                assert page.dark_theme is not None  # avoid inheriting the light color scheme
                scope['theme_picker'].value = 'dark'
                scope['change_theme'](None)
                await normal.sync_index()
                assert normal.index_database.is_file() and normal.index_root == str(pdfs)
                assert normal.root_field.read_only and not normal.root_field.can_request_focus and not normal.busy()
                assert normal.root_display.ignore_interactions and not normal.root_field.enable_interactive_selection
                before_db = normal.index_database.read_bytes()
                with patch.object(pdf_catalog, 'sync', side_effect=OSError('offline')):
                    await normal.sync_index()
                assert '前回取得したDBで検索できます' in normal.index_label.value
                assert before_db == normal.index_database.read_bytes()
                await normal.startup_sync()
                assert '取得失敗' not in normal.index_label.value
                normal.publish_field.value = ''  # no asynchronous startup work on restart tests
                scope['mode_dropdown'].value = 'PDFファイル名'
                scope['on_mode_change'](None)
                assert normal.view.visible and not scope['result_area'].visible
                assert not scope['excel_control_row'].visible
                assert scope['folder_settings_row'].controls[0] is normal.root_display
                assert scope['reference_panel'].content is scope['reference_data'].view
                assert not scope['reference_data'].rows[1].visible
                assert normal.publish_field not in normal.index_controls.controls
                assert normal.publish_field.label == '検索データ配信元フォルダ'
                assert normal.root_field.label == 'PDF検索先フォルダ'
                assert scope['output_folder_field'].label == 'PDF出力先フォルダ'
                assert normal.publish_button.content == 'フォルダを選択'
                assert scope['reference_actions'].controls[0] is scope['data_settings_button']
                assert scope['reference_actions'].controls[1].controls == [scope['data_sync_control'], scope['exit_button']]
                assert scope['reference_actions'].controls[1].alignment == app.ft.MainAxisAlignment.SPACE_BETWEEN
                assert scope['data_sync_control'].content is normal.sync_button
                assert normal.status_slot.content is scope['message']
                assert normal.toolbar.controls == [normal.status_slot, normal.toolbar_actions]
                assert not scope['bom_status_slot'].visible
                assert normal.search_button.height == scope['composite_mode'].search_button.height == 40
                mode_form = scope['mode_form']
                assert len(mode_form.controls[0].controls) == 1
                actions, folders = scope['criteria_row'].controls
                assert actions.width == scope['mode_dropdown'].width
                progress, buttons = actions.controls
                assert buttons.controls == [normal.clear_button, normal.search_button]
                assert progress.width == sum(button.width for button in buttons.controls) + buttons.spacing
                assert folders is normal.folder_button and folders.height == normal.search_button.height
                assert progress.content is normal.search_indicator
                assert scope['settings_action_row'] not in scope['mode_row'].controls
                assert scope['excel_control_row'] not in mode_form.controls
                scope['search_folder_field'].value = str(pdfs)
                scope['output_folder_field'].value = str(Path(temp) / 'export')
                assert not normal.results and not normal.preview_panel.visible
                async def preview_takes_focus():
                    await normal.preview_target.on_focus(None)

                normal.preview_target.focus = AsyncMock(side_effect=preview_takes_focus)
                normal.preview_list.scroll_to = AsyncMock()
                normal.query.value = ' '
                await normal.search()
                assert normal.files is None
                normal.query.value = 'F123/SS400'
                started_search, finish_search = asyncio.Event(), asyncio.Event()
                original_worker = normal.worker
                async def held_worker(work):
                    started_search.set()
                    await finish_search.wait()
                    reports = []
                    result = work(reports.append)
                    assert reports[0] == ('ファイル名を検索中：0/3件', 0.0)
                    assert reports[-1] == ('ファイル名を検索中：3/3件', 1.0)
                    return result
                normal.worker = held_worker
                pending = asyncio.create_task(normal.search())
                await started_search.wait()
                assert normal.search_indicator.visible and scope['message'].value == 'PDF索引を検索中…'
                assert normal.search_indicator.value is None
                finish_search.set()
                await pending
                normal.worker = original_worker
                assert not normal.search_indicator.visible
                assert normal.preview_panel.visible and normal.preview_index == 0
                assert normal.preview_paths[0] == normal.results[0]['path']
                normal.preview_target.focus.assert_awaited_once()
                await page.on_keyboard_event(SimpleNamespace(key='Arrow Down'))
                assert normal.preview_index == 1
                await page.on_keyboard_event(SimpleNamespace(key='Enter'))
                assert normal.selection == {logic.path_key(normal.preview_paths[1])}

                # Explicitly returning to a field during a scan keeps it ready for editing.
                await normal.preview_target.on_blur(None)
                normal.preview_target.focus.reset_mock()
                started_search.clear()
                finish_search.clear()
                with patch.object(normal, 'worker', held_worker):
                    pending = asyncio.create_task(normal.search())
                    await started_search.wait()
                    normal.exclude.on_click(SimpleNamespace(control=normal.exclude))
                    finish_search.set()
                    await pending
                assert normal.preview_panel.visible and normal.preview_index == 0
                normal.preview_target.focus.assert_not_awaited()
                await page.on_keyboard_event(SimpleNamespace(key='Arrow Down'))
                assert normal.preview_index == 0

                # Switching modes invalidates a pending search's results and focus request.
                previous_results = normal.results
                started_search.clear()
                finish_search.clear()
                with patch.object(normal, 'worker', held_worker):
                    pending = asyncio.create_task(normal.search())
                    await started_search.wait()
                    normal.activate(False)
                    normal.activate(True, focus=False)
                    finish_search.set()
                    await pending
                assert normal.results is previous_results and not normal.preview_panel.visible
                normal.preview_target.focus.assert_not_awaited()
                # Exercise queued progress on the real UI worker, not from the worker thread.
                release_progress = threading.Event()
                def slow_progress(report):
                    report(('照合中：1/2件', 0.5))
                    release_progress.wait(3)
                task = asyncio.create_task(original_worker(slow_progress))
                try:
                    for _ in range(20):
                        await asyncio.sleep(0.05)
                        if normal.search_indicator.value == 0.5:
                            break
                    assert normal.search_indicator.value == 0.5
                    assert scope['message'].value == '照合中：1/2件'
                finally:
                    release_progress.set()
                    await task
                def assert_progress(work):
                    reports = []
                    result = work(reports.append)
                    assert reports[0] == ('ファイル名を検索中：0/3件', 0.0)
                    assert reports[-1][1] == 1.0
                    return result
                with patch.object(normal, 'collect', side_effect=AssertionError('検索中に共有先を走査した')), patch.object(
                        normal, 'worker', new_callable=AsyncMock, side_effect=assert_progress):
                    await normal.search()
                with patch.object(normal, 'worker', new_callable=AsyncMock, side_effect=OSError('search failed')):
                    await normal.search()
                assert not normal.search_indicator.visible and not normal.busy()
                await normal.search()
                assert len(normal.results) == 2
                assert scope['message'].value == '検索結果：2件', scope['message'].value
                # New PDFs stay invisible until the daily snapshot is rebuilt and acquired.
                extra = pdfs / 'F123 SS400 EXTRA.pdf'
                extra.write_bytes((pdfs / 'F123 AL.pdf').read_bytes())
                await normal.search()
                assert len(normal.results) == 2
                pdf_catalog.ingest(pdfs, normal.index_database)
                await normal.search()
                assert len(normal.results) == 3
                extra.unlink()
                pdf_catalog.ingest(pdfs, normal.index_database)
                await normal.search()
                assert len(normal.results) == 2
                assert normal.folder_label(str(pdfs / 'nested' / 'F123 SS400.PDF')) == 'nested'
                normal.select_all()
                checked = set(normal.selection)
                normal.invert_results()
                assert not normal.selection
                normal.invert_results()
                assert normal.selection == checked
                with patch.object(normal.store, 'save', side_effect=OSError('disk full')):
                    await normal.add_selected()
                assert normal.selection == checked and not normal.items
                await normal.add_selected()
                assert len(normal.items) == 2
                assert normal.store.load() == normal.items
                for row in normal.result_table.rows:
                    addition = row.cells[-1].content.content
                    assert addition.controls[0].content.disabled
                    assert addition.controls[1].value == 'ストック済'
                    assert 'ストック済' not in row.cells[2].content.content.value
                # Selection saves serialize, preserve controls, and never disable the whole view.
                saved_rows = list(normal.stack_table.rows)
                with patch.object(normal, 'render', side_effect=AssertionError('selection rebuilt list')), \
                     patch.object(normal, 'set_busy', side_effect=AssertionError('selection disabled whole view')):
                    await asyncio.gather(normal.save_selection(False, logic.path_key(normal.items[0]['path'])),
                                         normal.save_selection(False, logic.path_key(normal.items[1]['path'])))
                    assert not any(i['selected'] for i in normal.items)
                    with patch.object(normal.store, 'save', side_effect=OSError('write denied')):
                        assert not await normal.save_selection(True)
                    assert not any(i['selected'] for i in normal.items)
                    await normal.save_selection(True)
                    await normal.invert_stock()
                    assert not any(i["selected"] for i in normal.items)
                    await asyncio.gather(normal.invert_stock(), normal.invert_stock())
                    assert not any(i["selected"] for i in normal.items)
                    await normal.invert_stock()
                assert all(a is b for a,b in zip(saved_rows, normal.stack_table.rows))
                assert normal.store.load() == normal.items and normal.pending_selection == 0
                normal.query.value = 'no-such-pdf'
                normal.preview_target.focus.reset_mock()
                await normal.search()
                normal.preview_target.focus.assert_not_awaited()
                assert not normal.results and all(a is b for a,b in zip(saved_rows, normal.stack_table.rows))
                assert not normal.preview_panel.visible and not normal.image.visible
                assert normal.preview_index is None and not normal.preview_paths
                normal.query.value = 'F123'
                normal.exclude.value = 'AL'
                await normal.search()
                assert len(normal.results) == 2
                clear_results = list(normal.results)
                clear_stock = [dict(item) for item in normal.items]
                await check_folder_name_filter(normal, pdf_catalog, pdfs)
                normal.folder_selection = {('nested',)}
                await normal.choose_folders()
                assert normal.folder_filter.is_open
                normal.query.value = 'F123'
                normal.exclude.value = 'AL'
                normal.clear_conditions()
                assert normal.query.value == normal.exclude.value == ''
                assert normal.folder_selection == set() and not normal.folder_filter.is_open
                assert normal.results == clear_results and normal.items == clear_stock
                assert normal.filtered_count == len(clear_results)
                assert '絞り込み' not in scope['message'].value
                normal.exclude.value = ''
                normal.select_all()
                assert not normal.selection  # already stacked
                normal.query.value = '"MAIN BRACKET"'
                await normal.search()
                assert len(normal.results) == 1 and len(normal.items) == 2
                normal.query.value = 'pdf'
                await normal.search()
                assert not normal.results
                normal.query.value = 'F123 AL'
                await normal.search()
                normal.select_all()
                await normal.add_selected()
                assert len(normal.items) == 3
                selected = [dict(i, selected=index != 1) for index, i in enumerate(normal.items)]
                await normal.commit(selected)
                normal.completed = lambda text: None
                await normal.export()
                output = list(Path('export').glob('*.pdf'))
                assert len(output) == 1
                assert not normal.search_indicator.visible
                with helper.fitz.open(output[0]) as doc:
                    assert len(doc) == 2
                    assert 'first' in doc[0].get_text() and 'third' in doc[1].get_text()
                assert len(normal.items) == 3 and normal.store.load() == selected
                # The real shared launcher must work during the batch lock, in stock order.
                launcher = scope['external_url_launcher']
                with patch.object(launcher, 'launch_url', new_callable=AsyncMock) as launch:
                    await normal.open_selected()
                    assert launch.await_count == 2
                    assert [call.args[0] for call in launch.await_args_list] == [
                        Path(i['path']).as_uri() for i in selected if i['selected']]
                assert normal.items == selected and not scope['pdf_action_state']['processing']
                with patch.object(launcher, 'launch_url', new_callable=AsyncMock,
                                  side_effect=[OSError('unavailable'), None]) as launch:
                    await normal.open_selected()
                    assert launch.await_count == 2
                    assert '開けなかったPDF：1件' in scope['message'].value
                with patch.object(normal.store, 'save', side_effect=OSError('disk full')):
                    await normal.commit([])
                assert normal.items == selected and not scope['pdf_action_state']['processing']
                missing = dict(normal.items[0])
                missing['path'] = str(pdfs / 'missing.pdf')
                await normal.commit([missing])
                await normal.export()
                assert len(list(Path('export').glob('*.pdf'))) == 1
                assert '参照できない' in scope['message'].value
                assert not normal.search_indicator.visible
                await normal.commit(selected)
                # A slow activation read must not replace newer search metadata.
                started, release = asyncio.Event(), asyncio.Event()
                async def delayed_metadata(function):
                    started.set()
                    await release.wait()
                    return {logic.path_key(selected[0]['path']): {'available': False}}
                with patch('normal_mode.asyncio.to_thread', side_effect=delayed_metadata):
                    activation = asyncio.create_task(normal.activate_async(normal.activation_generation))
                    await started.wait()
                    normal.activation_generation += 1
                    metadata_before = dict(normal.metadata)
                    release.set()
                    await activation
                assert normal.metadata == metadata_before
                scope['message'].value = 'PDF出力完了：99件'
                scope['mode_dropdown'].value = '構成部品表'
                scope['on_mode_change'](None)
                assert scope['message'].value == ''
                assert not normal.view.visible and scope['result_area'].visible
                assert scope['excel_control_row'] in mode_form.controls
                for row in scope['excel_control_row'].controls:
                    field, button = row.controls
                    assert field.expand
                    assert mode_form.width - row.spacing - button.width == normal.root_display.width
                assert scope['folder_settings_row'].controls[0] is normal.root_display
                assert scope['reference_panel'].content is scope['reference_data'].view
                scope['message'].value = 'PDF出力完了：88件'
                scope['mode_dropdown'].value = 'PDFファイル名'
                scope['on_mode_change'](None)
                assert scope['message'].value == f'検索結果：{len(normal.results)}件'
                normal.load_error = 'ストック読込エラー'
                normal.activate(True)
                assert scope['message'].value == normal.load_error
                normal.load_error = ''
                assert normal.items == selected
                left_widths = {}
                right_width = sum(control.width for control in scope['mode_row'].controls[1:])
                for width in (800, 1000, 1200, 1920, 1699, 1700):
                    page.width = width
                    scope['on_page_resize'](None)
                    assert normal.publish_field.width == max(280, min(620, width - 240))
                    assert normal.root_display.width == max(400, min(1000, width - 792))
                    assert scope['excel_control_row'] not in mode_form.controls
                    search_row = mode_form.controls[1]
                    assert search_row.controls[0] is normal.search_controls
                    left_widths[width] = mode_form.width
                    assert right_width == sum(control.width for control in scope['mode_row'].controls[1:])
                    assert scope['criteria_row'].controls[0].controls[1].controls == [
                        normal.clear_button, normal.search_button]
                    assert not normal.preview_panel.visible
                    assert len(normal.result_table.columns) == 5
                    assert len(normal.stack_table.columns) == len(normal.result_table.columns) + 1
                    current_path = min(600, max(450, width - 960))
                    expected_path = min(900, current_path * 1.5, max(160, width - 525))
                    assert normal.result_table.columns[1].fixed_width == expected_path
                    assert normal.stack_table.columns[1].fixed_width == expected_path
                    assert normal.result_table.columns[2].label.controls[0].controls[0].value == 'ファイル名'
                    assert normal.result_table.columns[2].label.controls[0].controls[1] is normal.preview_button
                    assert normal.stack_table.columns[2].label.controls[0].controls[1] is normal.stack_preview_button
                    assert normal.result_table.columns[2].label.controls[0].spacing == 14
                    assert width - expected_path - (46 + 96 + 100 + 16) >= 250
                    name_text = normal.stack_table.rows[0].cells[2].content.content
                    path_text = normal.stack_table.rows[0].cells[1].content.content
                    assert name_text.max_lines == 2 and not name_text.no_wrap
                    assert path_text.max_lines == 1 and path_text.no_wrap
                    assert normal.stack_table.rows[0].cells[2].content.on_hover is None
                    assert normal.result_table.columns[-1].label.controls[0].value == '追加'
                    assert normal.stack_table.columns[-1].label.controls[0].value == '選択'
                    assert len(normal.stack_table.rows) == 3
                    session.get_page_patch()
                assert left_widths[1920] - left_widths[1200] == 720
                normal.tabs.selected_index = 1
                normal.on_tab_change()
                assert normal.items == selected and not normal.image.visible
                normal.preview_target.focus = AsyncMock()
                normal.preview_list.scroll_to = AsyncMock()
                await normal.toggle_preview()
                assert normal.preview_panel.visible and normal.preview_listing.visible and not normal.tab_content.visible
                assert 'Esc 閉じる' in normal.preview_hint.value
                assert normal.stock_actions.visible and not normal.stock_actions.disabled
                assert not normal.result_actions.visible
                assert normal.folder_button.visible and not normal.folder_button.disabled
                assert normal.preview_close_button.visible
                assert normal.preview_list.item_extent == normal.stack_table.data_row_height
                assert all(row.height == normal.stack_table.data_row_height for row in normal.preview_rows)
                assert normal.preview_heading.controls[2].content.controls[1] is normal.preview_close_button
                assert normal.preview_heading.controls[2].content.spacing == 14
                assert normal.preview_hint.visible
                assert normal.preview_hint_strip.content.controls[1] is normal.preview_hint
                assert normal.toolbar_actions.controls == [normal.result_actions, normal.stock_actions]
                assert all(c.style == scope['BUTTON_STYLE_SECONDARY'] for c in normal.stock_actions.controls[:3])
                assert scope['header_gestures'].on_tap and not scope['mode_form'].disabled
                assert not scope['exit_button'].disabled and not scope['reference_actions'].disabled
                assert normal.preview_index == 0 and normal.preview_panel.width >= 350
                old_panel = max(350, page.width * .40)
                panel_limit = max(350, page.width - 263 - 440)
                expected_preview_panel = min(
                    old_panel + max(0, page.width - old_panel - 263) * .10,
                    panel_limit)
                preview_column_width = (page.width - expected_preview_panel - 263) / 2
                assert normal.preview_heading.controls[1].width == preview_column_width
                assert normal.preview_heading.controls[2].width == preview_column_width
                assert all(cell.width == preview_column_width
                           for cell in normal.preview_path_cells + normal.preview_name_cells)
                assert normal.preview_panel.width >= page.width * .40
                assert normal.preview_heading.controls[1].width == normal.preview_heading.controls[2].width
                assert all(cell.width == normal.preview_heading.controls[1].width
                           for cell in normal.preview_path_cells + normal.preview_name_cells)
                assert normal.preview_listing.controls[0].controls == [normal.preview_hint_strip, normal.preview_target]
                assert normal.preview_hint_strip.height == normal.tab_content.controls[0].padding.top
                assert normal.preview_panel.margin.top == normal.preview_hint_strip.height
                assert normal.preview_listing.controls[1].height == normal.result_table.heading_row_height
                assert normal.toolbar.height == scope['composite_mode'].toolbar.height == scope['table_toolbar'].height
                page.width = 1200
                normal.set_preview_layout()
                heading = normal.preview_heading
                file_name_header = heading.controls[2].content
                assert normal.preview_hint_offset.width == (
                    normal.preview_listing.controls[1].padding.left + 2 * heading.spacing
                    + sum(cell.width for cell in heading.controls[:2])
                    + file_name_header.controls[0].width + file_name_header.spacing)
                assert normal.preview_panel.width <= 1200 - 263 - 440
                divider = normal.preview_divider
                assert divider.control.visible
                before_drag = normal.preview_panel.width
                divider.control.on_horizontal_drag_start(SimpleNamespace(global_position=SimpleNamespace(x=600)))
                divider.control.on_horizontal_drag_update(SimpleNamespace(global_position=SimpleNamespace(x=530)))
                assert normal.preview_panel.width == before_drag + 70
                assert normal.preview_heading.controls[2].width >= 220
                await divider.control.on_horizontal_drag_end(SimpleNamespace(global_position=SimpleNamespace(x=470)))
                assert normal.preview_panel.width == before_drag + 130
                await check_preview_links(normal)
                assert divider.drag_start is None
                normal.close_preview()
                assert not divider.control.visible
                await normal.toggle_preview()
                assert normal.preview_panel.width == before_drag + 130
                assert normal.stack_table.columns[-2].label.alignment == app.ft.Alignment.CENTER
                preview_badge = normal.preview_heading.controls[-1].content.controls[1]
                assert preview_badge.content.value == str(sum(item['selected'] for item in normal.items))
                divider.adjustment = 0
                normal.set_preview_layout()
                assert normal.preview_heading.controls[1].width == normal.preview_heading.controls[2].width == 220
                page.width = 1700
                normal.set_preview_layout()
                await normal.preview_loop()
                assert normal.image.visible and Path(normal.image.src).is_file()
                normal.preview_viewport = normal.preview_list.item_extent
                normal.preview_focused = False
                normal.preview_target.focus.reset_mock()
                await page.on_keyboard_event(SimpleNamespace(key='Arrow Down'))
                normal.preview_target.focus.assert_not_awaited()
                assert normal.preview_index == 0
                await normal.preview_target.on_focus(None)
                normal.preview_list.scroll_to.reset_mock()
                await page.on_keyboard_event(SimpleNamespace(key='Arrow Down'))
                assert normal.preview_index == 1 and normal.preview_rows[0].bgcolor is None
                normal.preview_list.scroll_to.assert_awaited_once_with(offset=normal.preview_list.item_extent)
                normal.preview_focused = True
                with patch.object(normal.key_repeat, 'move', new_callable=AsyncMock) as repeated:
                    holding = iter([True, True, False])
                    await normal.key_repeat.run(SimpleNamespace(key='Arrow Down'),
                                                normal.key_repeat.sequence, lambda: next(holding))
                    assert repeated.await_count == 2
                await page.on_keyboard_event(SimpleNamespace(key='Enter'))
                assert normal.items[1]['selected'] and normal.store.load() == normal.items
                assert preview_badge.content.value == str(sum(item['selected'] for item in normal.items))
                await page.on_keyboard_event(SimpleNamespace(key='Enter'))
                assert normal.items == selected
                await page.on_keyboard_event(SimpleNamespace(key='Escape'))
                assert not normal.preview_panel.visible and not normal.preview_listing.visible and normal.tab_content.visible
                assert not normal.preview_divider.control.visible
                assert normal.stock_actions.visible and not normal.result_actions.visible
                assert not normal.preview_target.visible and not normal.preview_focused
                assert not normal.preview_close_button.visible
                assert scope['header_gestures'].on_tap and not scope['mode_form'].disabled
                normal.tabs.selected_index = 0
                normal.query.value = 'F123'
                normal.query.focus = AsyncMock()
                normal.preview_target.focus = AsyncMock(side_effect=preview_takes_focus)
                await normal.query.on_submit(SimpleNamespace(control=normal.query))
                # An already stocked PDF remains ineligible for a second addition.
                assert normal.preview_panel.visible
                normal.preview_target.focus.assert_awaited_once()
                assert normal.result_actions.visible and not normal.result_actions.disabled and normal.folder_button.visible
                assert normal.preview_heading.controls[-1].content.controls[1].content.value == '0'
                key = logic.path_key(normal.preview_paths[0])
                assert normal.preview_checks[key].disabled
                preview_columns = normal.preview_rows[0].content.controls
                assert 'ストック済' not in preview_columns[2].content.spans[0].text
                assert preview_columns[-1].content.controls[1].value == 'ストック済'
                normal.preview_focused = True
                await page.on_keyboard_event(SimpleNamespace(key='Enter'))
                assert key not in normal.selection
                await normal.preview_target.on_blur(None)
                held_sequence = normal.key_repeat.sequence - 1
                with patch.object(normal.key_repeat, 'move', new_callable=AsyncMock) as repeated:
                    await normal.key_repeat.run(SimpleNamespace(key='Arrow Down'), held_sequence, lambda: True)
                    repeated.assert_not_awaited()
                normal.exclude.value = 'AL'
                assert not await scope['input_focus'].restore_preferred_focus()
                await page.on_keyboard_event(SimpleNamespace(key='Enter'))
                normal.exclude.focus = AsyncMock()
                async def preview_loses_focus_after_first_request():
                    await preview_takes_focus()
                    await normal.preview_target.on_blur(None)

                # The native focus request can be followed by blur as the list refreshes.
                focus_requests = iter((preview_loses_focus_after_first_request, preview_takes_focus))

                async def deliver_focus_event():
                    await next(focus_requests)()

                normal.preview_target.focus = AsyncMock(side_effect=deliver_focus_event)
                await normal.exclude.on_submit(SimpleNamespace(control=normal.exclude))
                normal.exclude.focus.assert_awaited_once()
                assert normal.preview_panel.visible and len(normal.preview_paths) == 2
                assert normal.preview_index == 0 and normal.preview_paths[0] == normal.results[0]['path']
                assert normal.preview_target.focus.await_count == 2
                await page.on_keyboard_event(SimpleNamespace(key='Arrow Down'))
                assert normal.preview_index == 1
                normal.preview_target.focus = AsyncMock(side_effect=preview_takes_focus)
                normal.exclude.value = ''
                # Changing tabs and opening and closing repeatedly must keep
                # the normal and preview controls under their original parent.
                normal.tabs.selected_index = 1
                normal.on_tab_change()
                await normal.search()
                assert normal.tabs.selected_index == 0 and not normal.preview_stock
                normal.on_tab_change()  # Delayed notification from the search's switch to results.
                assert normal.preview_panel.visible
                saved_items = list(normal.items)
                normal.clear_conditions()
                with patch.object(normal, 'scan_folders', new_callable=AsyncMock) as scan:
                    await normal.search()
                    scan.assert_not_called()
                assert not normal.results and not normal.selection and not normal.preview_panel.visible
                assert normal.items == saved_items
                normal.query.value = 'F123'
                await normal.search()
                normal.close_preview()
                for index in range(20):
                    normal.tabs.selected_index = index % 2
                    normal.on_tab_change()
                    assert [item.visible for item in normal.tab_content.controls] == [index % 2 == 0, index % 2 == 1]
                    session.get_page_patch()
                    await normal.toggle_preview()
                    session.get_page_patch()
                    assert normal.preview_listing.visible and not normal.tab_content.visible
                    assert normal.lists.controls == [normal.tab_content, normal.preview_listing]
                    assert len(normal.preview_list.controls) == len(normal.items if index % 2 else normal.results)
                    assert normal.preview_index == 0
                    await normal.toggle_preview()
                    session.get_page_patch()
                    assert normal.tab_content.visible and not normal.preview_listing.visible
                    assert normal.folder_button.visible
                    assert normal.result_actions.visible == (index % 2 == 0)
                    assert normal.stock_actions.visible == (index % 2 == 1)
                await normal.search()
                assert normal.preview_panel.visible and normal.preview_focused
                scope['set_pdf_action_processing'](True)
                before = list(normal.items)
                await normal.commit([])
                await normal.search()
                assert normal.items == before and normal.view.disabled and normal.search_controls.disabled
                scope['set_pdf_action_processing'](False)
                await asyncio.sleep(0.05)
                assert logic.StackStore('normal_stack.json').load() == selected
                # A fresh main() must restore the stored mode using the current display name.
                mode_names = {'構成部品表': '構成部品表（指定シート）',
                              '複合': '構成部品表（全体）と仕様', 'PDFファイル名': 'PDFファイル名'}
                for mode in ('構成部品表', '通常', 'PDFファイル名', '複合'):
                    scope['mode_dropdown'].value = mode
                    scope['on_mode_change'](None)
                    assert json.loads(Path('config.json').read_text(encoding='utf-8'))['search_mode'] == mode
                    fresh = {}
                    def capture_restart(frame, event, arg):
                        if event == 'return' and frame.f_code is app.main.__code__:
                            fresh.update(frame.f_locals)
                    restart = helper.Session(helper.MemoryConnection())
                    restart.start_updates_scheduler()
                    restart.get_page_patch()
                    restart_token = helper._context_page.set(restart.page)
                    try:
                        with (patch('normal_mode.NormalMode.focus', new_callable=AsyncMock),
                              patch.object(app.ft.TextField, 'focus', new_callable=AsyncMock)):
                            sys.setprofile(capture_restart)
                            app.main(restart.page)
                            sys.setprofile(old_profile)
                            await asyncio.sleep(0.05)
                        expected = 'PDFファイル名' if mode == '通常' else mode
                        dropdown = fresh['mode_dropdown']
                        assert dropdown.value == expected
                        assert next(option.text for option in dropdown.options if option.key == expected) == mode_names[expected]
                        assert fresh['normal_mode'].view.visible == (expected == 'PDFファイル名')
                        assert fresh['composite_mode'].view.visible == (expected == '複合')
                    finally:
                        sys.setprofile(old_profile)
                        restart.close()
                        helper._context_page.reset(restart_token)
                scope['mode_dropdown'].value = 'PDFファイル名'
                scope['on_mode_change'](None)
                normal.tabs.selected_index = 1
                normal.on_tab_change()
                await normal.uncheck_all()
                assert normal.clear_stock_button.visible and not normal.clear_stock_button.disabled
                assert normal.stack_tab.label.controls[-1] is normal.clear_stock_button
                assert normal.remove_stock_button.disabled
                await normal.set_row_check(True, logic.path_key(normal.items[0]['path']), True)
                paths = [Path(item['path']) for item in normal.items]
                with (patch.object(type(page), 'show_dialog') as show_dialog,
                      patch.object(type(page), 'pop_dialog')):
                    normal.remove_stock_button.on_click(None)
                    prompt = show_dialog.call_args.args[0]
                    assert prompt.modal and prompt.title.value == 'PDFストックの1件を削除しますか？'
                    prompt.actions[0].on_click(None)
                    assert len(normal.items) == len(paths)
                    normal.remove_stock_button.on_click(None)
                    await show_dialog.call_args.args[0].actions[-1].on_click(None)
                    assert [item['path'] for item in normal.items] == [str(path) for path in paths[1:]]
                    normal.clear_stock_button.on_click(None)
                    assert 'を全削除' in show_dialog.call_args.args[0].title.value
                    await show_dialog.call_args.args[0].actions[-1].on_click(None)
                assert not normal.items and not normal.store.load()
                assert all(path.exists() for path in paths)
                await check_result_limit(normal, page, session, pdf_catalog, pdfs)
                print('PASS: query, stack persistence, confirmed stock removal, ordered output, errors, mode switching, resize, preview, locks')
            finally:
                sys.setprofile(old_profile)
                session.close()
                helper._context_page.reset(token)
        finally:
            os.chdir(previous)


if __name__ == '__main__':
    asyncio.run(run(Path(sys.argv[1] if len(sys.argv)>1 else '.').resolve()))
