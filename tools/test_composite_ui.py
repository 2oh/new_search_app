"""Real Flet control/session regression without native Excel or live network paths."""
import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
import threading
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_ui_state import load
from composite_fixture import create


async def check_tab_badges(scope, database):
    import flet as ft

    normal = scope['normal_mode']
    composite = scope['composite_mode']
    sheets = composite.sheet_stock
    tabs = (normal.result_tab, normal.stack_tab, composite.result_tab, composite.stock_tab,
            sheets.results_tab, sheets.stock_tab)

    def assert_counts(positive):
        pair = ((ft.Colors.TERTIARY, ft.Colors.ON_TERTIARY) if positive
                else (ft.Colors.PRIMARY, ft.Colors.ON_PRIMARY))
        for tab in tabs:
            badge = tab.label.controls[1]
            assert (int(badge.content.value) > 0) == positive
            assert (badge.bgcolor, badge.content.color) == pair

    original_theme = scope['theme_picker'].value

    def set_theme(choice):
        scope['theme_picker'].value = choice
        scope['change_theme'](None)
        assert normal.page.theme_mode == ft.ThemeMode(choice)

    async def clear_all():
        normal.close_preview()
        normal.clear_conditions()
        normal.query.value = '該当なしバッジ確認'
        await normal.search()
        assert await normal.commit([])
        composite.replace_results([])
        assert await composite.commit([])
        sheets.replace_results([])
        assert sheets.save([])

    try:
        normal.index_database = database
        scope['mode_dropdown'].value = 'PDFファイル名'
        scope['on_mode_change'](None)
        await clear_all()
        assert_counts(False)
        normal.query.value = '作図照合'
        with patch.object(normal, 'focus_search_preview', new_callable=AsyncMock):
            await normal.search()
        normal.select_all()
        assert normal.selection_heading(False).controls[1].bgcolor == ft.Colors.PRIMARY
        await normal.add_selected()
        scope['mode_dropdown'].value = '複合'
        scope['on_mode_change'](None)
        composite.show_results()
        await composite.search()
        await composite.select_all()
        assert composite.selection_badge.bgcolor == ft.Colors.SECONDARY
        await composite.add_selected()
        composite.show_sheets(False)
        await composite.search()
        sheets.select_all(True)
        assert sheets.selection_badge.bgcolor == ft.Colors.SECONDARY
        sheets.add()
        for theme in ('dark', 'light'):
            set_theme(theme)
            assert_counts(True)
        scope['mode_dropdown'].value = 'PDFファイル名'
        scope['on_mode_change'](None)
        await clear_all()
        for theme in ('light', 'dark'):
            set_theme(theme)
            assert_counts(False)
    finally:
        set_theme(original_theme)


async def exercise(scope, destination):
    import composite_catalog
    import flet as ft
    import pdf_catalog
    composite = scope['composite_mode']
    composite.query.focus = AsyncMock()
    composite.key_target.focus = AsyncMock()
    composite.list.scroll_to = AsyncMock()
    normal = scope['normal_mode']
    normal.focus = AsyncMock()
    bom_preview = scope['bom_preview']
    assert composite.preview_button.style == normal.preview_button.style == bom_preview.button.style
    assert composite.preview_button.width == normal.preview_button.width
    assert composite.preview_button.height == normal.preview_button.height == bom_preview.button.height
    assert composite.preview_panel.bgcolor == normal.preview_panel.bgcolor == bom_preview.panel.bgcolor
    assert composite.preview_label.color == normal.preview_label.color == bom_preview.label.color
    composite.database = destination/'composite.sqlite'
    create(composite.database, destination/'books')
    normal.index_database = destination/'pdf.sqlite'
    pdfs = destination/'pdfs'
    pdfs.mkdir(exist_ok=True)
    import fitz
    first_pdf, second_pdf = '123 ｶﾞ Ｆirst.PDF', '123 ガ Second.pdf'
    for name in (first_pdf, second_pdf):
        with fitz.open() as document:
            document.new_page().insert_text((72,72),name)
            document.save(pdfs/name)
    pdf_catalog.ingest(pdfs,normal.index_database)
    normal.refresh_index_label()
    scope['mode_dropdown'].value = '複合'
    scope['on_mode_change'](None)
    mode_form = scope['mode_form']
    search_row = mode_form.controls[1]
    assert search_row.controls[0] is composite.search_controls
    assert mode_form.width > normal.root_display.width
    filters = composite.filters
    assert len(mode_form.controls[0].controls) == 1
    assert composite.search_pdf_names.label == 'PDFファイル名からも検索' and not composite.search_pdf_names.value
    assert composite.search_workbook_names.label == '構成部品表ファイル名からも検索'
    assert not composite.search_workbook_names.value
    search_section = scope['fixed_controls'].content.controls[1]
    criteria_row = scope['criteria_row']
    assert search_section.controls[1] is criteria_row
    actions, filter_controls = criteria_row.controls
    assert actions.width == scope['mode_dropdown'].width
    progress, buttons = actions.controls
    assert buttons.controls == [composite.clear_button, composite.search_button]
    assert progress.width == sum(button.width for button in buttons.controls) + buttons.spacing
    assert filter_controls is filters and filters.padding.left == 0
    assert all(button.height == composite.search_button.height for button in composite.filter_actions.controls)
    assert progress.content is composite.progress
    assert search_section.spacing == composite.search_controls.spacing
    assert scope['reference_separator'].height == 2 * composite.query.height + composite.search_controls.spacing
    assert filters.content.controls == [composite.filter_fields, composite.filter_actions]
    assert composite.filter_fields.controls == [composite.ids, composite.start, composite.end,
                                               composite.search_pdf_names, composite.search_workbook_names]
    assert [button.content for button in composite.filter_actions.controls] == [
        '架装種別', 'ASSY種別', '旧車両仕様', '新車両仕様']
    assert composite.new_specification_button.disabled
    left_edge = mode_form.controls[0].width + mode_form.spacing
    for width in (400, 608, 700, 1000):
        composite.resize_filter_row(width, left_edge)
        assert filters.padding.left == left_edge
        for row in filters.content.controls:
            assert (left_edge + sum(control.width for control in row.controls)
                    + (len(row.controls) - 1) * row.spacing <= filters.width)
        assert width <= filters.width < 1200
    composite.resize_filter_row(mode_form.width - left_edge)
    assert composite.query.input_filter is None and composite.exclude.input_filter is None
    for field in (composite.ids, composite.start, composite.end):
        assert field.input_filter is None and field.on_change is None and field.on_selection_change is None
        assert field.on_submit == composite.search
    assert composite.view.visible and not normal.view.visible and not scope['result_area'].visible
    mode_dropdown = scope['mode_dropdown']
    assert [(option.key, option.text) for option in mode_dropdown.options] == [
        ('PDFファイル名', 'PDFファイル名'),
        ('複合', '構成部品表（全体）と仕様'),
        ('構成部品表', '構成部品表（指定シート）'),
    ]
    assert mode_form.controls[0].width == mode_dropdown.width
    page = scope['page']
    reference = scope['reference_data']
    pdf_row, bom_row, specification_row = reference.rows
    assert [row for row in reference.view.controls[1:] if row.visible] == [bom_row, specification_row, pdf_row]
    previous_message = normal.message.value
    tail_slope_folders = {'ﾋｯﾌﾟﾀﾞｳﾝ(ﾃｰﾙｽﾛｰﾌﾟ)', 'ヒップダウン（テールスロープ）'}
    with patch.object(composite_catalog, 'Catalog', side_effect=AssertionError('catalog loaded before search')) as load_catalog:
        mixed_width_folders = {'ﾀｲﾌﾟAb1', 'タイプＡｂ１'}
        choices = composite_catalog.FilterChoices(tail_slope_folders | mixed_width_folders, set(), {})
        with patch.object(composite_catalog, 'load_filter_choices', return_value=choices):
            await composite.choose_folders()
            folder_dialog = page._dialogs.controls[-1]
            find, listing = folder_dialog.content.controls
            find.value = 'テール'
            find.on_change(None)
            tail_slope, = listing.controls
            assert tail_slope.label == 'テールスロープ'
            tail_slope.value = True
            tail_slope.on_change(SimpleNamespace(control=tail_slope))
            folder_dialog.actions[-1].on_click(None)
            assert composite.folders == tail_slope_folders
            assert composite.folder_filter_button.style is composite.conditions_active_style
            await composite.folder_filter_button.on_click(None)
            folder_dialog = page._dialogs.controls[-1]
            tail_slope = next(box for box in folder_dialog.content.controls[1].controls if box.label == 'テールスロープ')
            assert tail_slope.value
            tail_slope.value = False
            tail_slope.on_change(SimpleNamespace(control=tail_slope))
            folder_dialog.actions[-1].on_click(None)
            assert not composite.folders
            await composite.choose_folders()
            folder_dialog = page._dialogs.controls[-1]
            find, listing = folder_dialog.content.controls
            find.value = 'ﾀｲﾌﾟab1'
            find.on_change(None)
            mixed, = listing.controls
            assert mixed.label == 'タイプＡｂ１'
            mixed.value = True
            mixed.on_change(SimpleNamespace(control=mixed))
            folder_dialog.actions[-1].on_click(None)
            assert composite.folders == mixed_width_folders
            await composite.folder_filter_button.on_click(None)
            folder_dialog = page._dialogs.controls[-1]
            folder_dialog.actions[0].on_click(None)
            folder_dialog.actions[-1].on_click(None)
            assert not composite.folders
        await composite.choose_folders()
        folder_dialog = page._dialogs.controls[-1]
        folders = folder_dialog.content.controls[1].controls
        assert [box.label for box in folders] == ['タイプＡ', 'タイプＢ']
        folders[0].value = True
        folders[0].on_change(SimpleNamespace(control=folders[0]))
        folder_dialog.actions[-2].on_click(None)
        assert not composite.folders
        await composite.choose_folders()
        folder_dialog = page._dialogs.controls[-1]
        first_folder = folder_dialog.content.controls[1].controls[0]
        first_folder.value = True
        first_folder.on_change(SimpleNamespace(control=first_folder))
        folder_dialog.actions[-1].on_click(None)
        assert composite.folders == {'タイプA'}
        await composite.choose_sheets()
        sheet_dialog = page._dialogs.controls[-1]
        sheet_column = sheet_dialog.content.controls[1].controls[0].controls[0]
        assert [box.label for box in sheet_column.controls] == ['ASSY2', '架台', '補助']
        for box in sheet_column.controls:
            if box.label == '架台':
                box.value = True
                box.on_change(SimpleNamespace(control=box))
        sheet_dialog.actions[-1].on_click(None)
        assert composite.sheets == {'架台'}
        assert composite.assy_filter_button.style is composite.conditions_active_style
        assert composite.conditions_button.style is None
        assert normal.message.value == previous_message and not normal.busy()
        assert composite.catalog is None
        load_catalog.assert_not_called()
    live_database = composite.database
    open_dialogs = [dialog for dialog in page._dialogs.controls if dialog.open]
    try:
        composite.database = destination/'missing_bom.sqlite'
        await composite.choose_folders()
        assert normal.message.value.startswith('構成部品表DBを読み込めません：')
        assert [dialog for dialog in page._dialogs.controls if dialog.open] == open_dialogs
        assert not normal.busy()
        assert composite.folders == {'タイプA'} and composite.sheets == {'架台'}
    finally:
        composite.database = live_database
    composite.ids.value = '0001'
    composite.query.value = 'SS400'
    await composite.search()
    assert isinstance(composite.catalog, composite_catalog.Catalog)
    composite.clear_filter_choices()
    assert len(composite.results) == 1, scope['message'].value
    assert not composite.preview_panel.visible and not composite.preview_hint.visible
    assert composite.tabs.selected_index == 0
    group = composite.results[0]
    assert len(group['pdfs']) == 2 and group['name'] == 'ブラケット'
    pdf_column = composite.row_cache[group['key']]['core'].controls[4].content.content
    assert {item.controls[1].content.value for item in pdf_column.controls} == {first_pdf, second_pdf}
    import specification_catalog as spec
    from specification_batch import publish as publish_spec
    from openpyxl import Workbook
    source = destination / spec.SOURCE_NAME
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = spec.SHEET
    for column, title in spec.HEADERS.items():
        sheet.cell(2, column, title)
    for row, (vehicle, maker, width) in enumerate(
            (('0001', '日野', 2300), ('1002', '扶桑', 2500), ('9999', 'いすゞ', 2600)), 3):
        for column, value in ((2, vehicle), (6, maker), (18, width)):
            sheet.cell(row, column, value)
    sheet['J3'] = 'ｽﾗｲﾄﾞ'
    sheet['J4'] = 'ｾﾙﾌ'
    workbook.save(source)
    workbook.close()
    composite.specification_database = composite.specification.database = destination / 'local-spec.sqlite'
    built = destination / 'built-spec.sqlite'
    spec.build(source, built)
    publication = destination / 'spec-share'
    publish_spec(built, publication)
    with patch.object(composite, 'sync_index', new_callable=AsyncMock):
        assert await composite.sync_sources(publication) == ''
    assert composite.vehicle_specs == {'0001': ('日野', 'スライド'), '1002': ('三菱ふそう', 'セルフ'),
                                      '9999': ('いすゞ', None)}
    original_occurrence = group['occurrences'][0]
    same_sheet = dict(original_occurrence, path=str(destination/'second.xlsx'), product_id='1002', folder='タイプB')
    missing = dict(original_occurrence, path=str(destination/'third.xlsx'), product_id='1003', folder='')
    assy, _ = composite.assy_cell(dict(group, occurrences=[original_occurrence, same_sheet, missing]), True)
    *sections, collapse = assy.content.controls
    assert collapse.content == '折りたたむ'
    sections = [line.content.controls for line in sections]
    base = composite.assy_aliases.get(original_occurrence['sheet'], original_occurrence['sheet'])
    assert [row[0].value for row in sections] == [f'{base}（タイプＡ）', f'{base}（タイプＢ）', base]
    assert all(row[0].max_lines == 1 for row in sections)
    links = [row[1].controls[0].controls[0] for row in sections]
    assert [link.content.value for link in links] == ['H0001', 'F1002', '1003']
    with patch.object(composite, 'open_occurrence', new_callable=AsyncMock) as opened:
        await links[1].on_click(None)
        assert opened.call_args.args[0] == same_sheet
    tail_slope_sources = [dict(original_occurrence, path=str(destination/folder/f'{index}.xlsx'),
                               product_id=f'{index:04}', folder=folder)
                          for index, folder in enumerate(sorted(tail_slope_folders), 1)]
    assy, _ = composite.assy_cell(dict(group, occurrences=tail_slope_sources), True)
    section, = assy.content.controls
    heading, vehicles = section.content.controls
    assert heading.value == f'{base}（テールスロープ）'
    with patch.object(composite, 'open_occurrence', new_callable=AsyncMock) as opened:
        await vehicles.controls[0].controls[0].on_click(None)
        opened.assert_awaited_once_with(tail_slope_sources[0])
    # Keep the remaining regressions independent of the optional specification snapshot.
    composite.vehicle_specs = {}
    composite.row_cache.clear()
    composite.render()
    with (patch.object(type(composite.page), 'show_dialog') as show_dialog,
          patch.object(type(composite.page), 'pop_dialog')):
        composite.open_conditions()
        panel = show_dialog.call_args.args[0]
        assert panel.title.value == '旧車両仕様'
        names = [row.controls[0].content for row in panel.content.controls if isinstance(row, ft.Row)]
        assert names.index('排ガス規制') + 1 == names.index('車型')
        assert '架装種別' not in names and 'ASSY種別' not in names
        original_width, original_height = page.width, page.height
        try:
            with patch.object(spec, 'options', return_value=[f'{i:03}' for i in range(75)]):
                for width, height in ((1200, 1050), (640, 640), (460, 440)):
                    page.width, page.height = width, height
                    await composite.specification.choose('customer')
                    listing = show_dialog.call_args.args[0].content.controls[1]
                    assert listing.height == min(720, height - 220)
                    assert len(listing.controls) == 75 and listing.controls[-1].label == '074'
                    await composite.specification.choose('gvw')
                    listing = show_dialog.call_args.args[0].content.controls[1]
                    assert listing.height == min(720, height - 220)
                    if width >= 640:
                        column_count = 3 if width == 1200 else 2
                        assert len(listing.controls[0].controls) == column_count
                        assert sum(len(col.controls) for row in listing.controls for col in row.controls) == 75
                    else:
                        assert len(listing.controls) == 75
        finally:
            page.width, page.height = original_width, original_height
        await composite.specification.choose('maker')
        dialog = show_dialog.call_args.args[0]
        for checkbox in dialog.content.controls[1].controls:
            checkbox.value = True
            checkbox.on_change(SimpleNamespace(control=checkbox))
        dialog.actions[-1].on_click(None)
        assert [chip.label.value for chip in composite.condition_controls['maker'].controls] == ['三菱ふそう', '日野']
        assert composite.conditions_button.content == '旧車両仕様'
        assert composite.conditions_button.style is not None
        assert composite.conditions_button.style.bgcolor[ft.ControlState.DEFAULT] == ft.Colors.AMBER_400
        assert composite.folder_filter_button.style is None and composite.assy_filter_button.style is None
        await composite.specification.choose('deck_width')
        dialog = show_dialog.call_args.args[0]
        column = dialog.content.controls[1].controls[0].controls[0]
        assert [box.label for box in column.controls] == ['2300', '2500']
        checkbox = next(box for box in column.controls if box.label == '2500')
        checkbox.value = True
        checkbox.on_change(SimpleNamespace(control=checkbox))
        dialog.actions[-1].on_click(None)
        assert composite.conditions_button.content == '旧車両仕様'
        panel.actions[-1].on_click(None)
    assert composite.specification.selected == {'maker': {'日野', '三菱ふそう'}, 'deck_width': {'2500'}}
    assert not composite.condition_controls
    await composite.search()  # Manual vehicle 0001 and specification vehicle 1002 do not intersect.
    assert composite.results == []
    composite.ids.value = ''
    await composite.search()
    assert {entry['product_id'] for item in composite.results for entry in item['occurrences']} == {'1002'}
    composite.clear_conditions()
    assert not composite.specification.selected
    with patch.object(composite, 'ensure_catalog', new_callable=AsyncMock) as load_catalog:
        await composite.search()
        load_catalog.assert_not_called()
    assert not composite.results and not composite.selection
    composite.ids.value = '0001'
    composite.query.value = 'SS400'
    await composite.search()
    normal.query.value = '１２３'
    await normal.search()
    assert len(normal.results) == 2
    assert {row.cells[2].content.content.value for row in normal.result_table.rows} == {first_pdf, second_pdf}
    sample = pdfs / 'タイプA' / '試作'
    sample.mkdir(parents=True)
    (sample / '123 extra.pdf').touch()
    bulk = pdfs / 'タイプB'
    bulk.mkdir()
    for index in range(498):
        (bulk / f'extra123-{index}.pdf').touch()
    pdf_catalog.ingest(pdfs, normal.index_database)
    await normal.search()
    assert '500件を超えました' in normal.message.value
    assert not normal.results and not normal.result_table.rows and normal.match_count == 501
    filter_panel = normal.folder_filter
    assert not filter_panel.is_open
    previous_visibility = normal.view.visible
    normal.view.visible = True
    with patch.object(normal, 'focus_search_preview', new_callable=AsyncMock):
        await normal.choose_folders()
        count, listing = filter_panel.count_label, filter_panel.listing
        assert filter_panel.is_open and not filter_panel.apply_button.disabled and '501件' in count.value
        assert filter_panel.dialog.modal and filter_panel.dialog.content.height > 200
        assert listing.expand
        assert [row.controls[3].value for row in listing.controls] == ['（検索先直下）', 'タイプA', 'タイプB']
        listing.controls[1].controls[1].on_click(None)
        child = listing.controls[2].controls[2]
        child.value = True
        child.on_change(SimpleNamespace(control=child))
        assert count.value == '対象 1件'
        filter_panel.apply()
        assert not filter_panel.is_open and not normal.results
        assert normal.folder_button.style is normal.folder_active_style
        await normal.search()
        assert len(normal.results) == 1
        normal.select_all()
        checked = set(normal.selection)
        results = list(normal.results)
        await normal.choose_folders()
        filter_panel.reset()
        filter_panel.select((), True)
        filter_panel.select(('タイプB',), True)
        filter_panel.apply()
        assert normal.results == results and normal.selection == checked
        await normal.search()
        assert len(normal.results) == 500 and not normal.selection

        normal.query.value = ''
        normal.exclude.value = 'second'
        await normal.choose_folders()
        filter_panel.reset()
        assert not filter_panel.apply_button.disabled
        filter_panel.select((), True)
        assert filter_panel.count_label.value == '対象 1件'
        filter_panel.apply()
        assert len(normal.results) == 500
        with patch.object(normal.exclude, 'focus', new_callable=AsyncMock):
            await normal.exclude.on_submit(SimpleNamespace(control=normal.exclude))
        assert [Path(result['path']).name for result in normal.results] == [first_pdf]

        normal.set_folder_selection({('タイプA', '試作')})
        normal.query.value = 'second'
        normal.exclude.value = ''
        await normal.choose_folders()
        assert not filter_panel.children and filter_panel.count_label.value == '対象 1件'
        assert not filter_panel.draft
        filter_panel.dismiss()
        assert normal.folder_selection == {('タイプA', '試作')}
        await normal.search()
        assert not normal.results and normal.folder_selection == {('タイプA', '試作')}
        assert normal.folder_button.style is normal.folder_active_style
        await normal.choose_folders()
        filter_panel.reset()
        filter_panel.apply()
        assert not normal.folder_selection and not normal.results
        await normal.search()
        assert [Path(result['path']).name for result in normal.results] == [second_pdf]
    normal.close_preview()
    normal.view.visible = previous_visibility
    for path in (*bulk.glob('*.pdf'), *sample.glob('*.pdf')):
        path.unlink()
    pdf_catalog.ingest(pdfs, normal.index_database)
    model = composite.catalog
    baseline_rows = model.rows
    await composite.select_all()
    matching = next(row for row in baseline_rows if row['key'] == group['key'] and row['eligible'])
    model.rows = [dict(matching, key=str(index)) for index in range(201)]
    with patch.object(composite_catalog, 'attach_pdfs') as attach:
        await composite.search()
        attach.assert_not_called()
    assert '200部品を超えました' in normal.message.value
    assert not composite.results and not composite.selection and not composite.list.controls
    model.rows = [*model.rows[:200], matching | {'key': '0', 'row_number': matching['row_number'] + 1}]
    groups = model.search(contains='SS400', ids='0001', max_results=200)
    assert len(groups) == 200 and len(next(g for g in groups if g['key'] == '0')['occurrences']) == 2
    composite.tabs.selected_index = 2
    composite.on_tab_change()
    model.rows = [dict(matching, sheet_id=index, sheet=f'架台{index}') for index in range(101)]
    await composite.search()
    assert '100シートを超えました' in normal.message.value
    assert not composite.sheet_stock.results
    model.rows.pop()
    await composite.search()
    assert len(composite.sheet_stock.results) == 100
    composite.tabs.selected_index = 0
    composite.on_tab_change()
    model.rows = baseline_rows
    await composite.search()
    await composite.select_all()
    await composite.add_selected()
    assert len(composite.items) == 1 and not normal.items
    # Same vehicle/sheet in different workbooks must remain separate links.
    original = group['occurrences'][0]
    different = dict(original,path=str(destination/'other.xlsx'))
    assy, _ = composite.assy_cell(dict(group,occurrences=[original,dict(original),different]), True)
    labels = assy.content.controls[0].content.controls[1].controls[0].controls
    assert len(labels)==2 and labels[0].tooltip != labels[1].tooltip
    assert labels[0].tooltip.splitlines()[2].startswith('更新日時：2026-11-11 '), labels[0].tooltip
    source = Path(original['path'])
    assert labels[0].tooltip.splitlines()[:2] == [f'構成部品表パス：{source.parent.name}', f'ファイル名：{source.name}']
    with patch.object(composite, 'open_occurrence', new_callable=AsyncMock) as opened:
        await labels[1].on_click(None)
        assert opened.call_args.args[0]['path']==different['path']
    converted = dict(different, sheet='ASSY2')
    composite.replace_assy_aliases({original['sheet']: '台枠', 'ASSY2': '台枠'})
    assy, _ = composite.assy_cell(dict(group, occurrences=[original, converted]), True)
    section, = assy.content.controls
    assert section.content.controls[0].value == '台枠（タイプＡ）'
    labels = section.content.controls[1].controls[0].controls
    assert labels[1].tooltip.endswith('元シート名：ASSY2')
    with patch.object(composite, 'open_occurrence', new_callable=AsyncMock) as opened:
        await labels[1].on_click(None)
        assert opened.call_args.args[0]['sheet'] == 'ASSY2'
    composite.replace_assy_aliases({})
    composite.render()
    from app_theme import assy_year_colors
    years = ['2602', '2501', '2601']
    sample_occurrences = [dict(original, path=str(destination/f'{year}.xlsx'), product_id=year)
                          for year in years]
    for theme in (ft.ThemeMode.DARK, ft.ThemeMode.LIGHT):
        scope['theme_picker'].value = theme.value
        scope['change_theme'](None)
        assert composite.page.theme_mode == theme
        colors = [assy_year_colors(f'2{digit}01', theme) for digit in range(10)]
        assert len({background for background, _ in colors}) == 10
        assert colors == [assy_year_colors(f'1{digit}02', theme) for digit in range(10)]
        mixed, _ = composite.assy_cell(dict(group, occurrences=sample_occurrences), True)
        same_color_year = dict(sample_occurrences[0], product_id='1602')
        only, _ = composite.assy_cell(dict(group, occurrences=[same_color_year]), True)
        mixed_labels = mixed.content.controls[0].content.controls[1].controls[0].controls
        only_label = only.content.controls[0].content.controls[1].controls[0].controls[0]
        assert [label.content.value for label in mixed_labels] == sorted(years)
        assert mixed_labels[1].bgcolor == mixed_labels[2].bgcolor == only_label.bgcolor
        assert mixed_labels[0].bgcolor != only_label.bgcolor
        assert only_label.bgcolor == assy_year_colors('2602', theme)[0]
        assert assy_year_colors('2602', ft.ThemeMode.DARK) != assy_year_colors('2602', ft.ThemeMode.LIGHT)
    scope['theme_picker'].value = 'dark'
    scope['change_theme'](None)
    columns = composite.assy_columns
    composite.assy_columns = 2
    extra_assy = dict(sample_occurrences[0], sheet='別ASSY')
    wrapped, _ = composite.assy_cell(dict(group, occurrences=[*sample_occurrences, extra_assy]), True)
    assert wrapped.padding is None
    part_row = composite.row_cache[group['key']]['row']
    assert part_row.padding.top == 0
    assert part_row.content.controls[0].padding.top == 6
    first_assy, second_assy = wrapped.content.controls[:2]
    lines = [*first_assy.content.controls[1].controls, *second_assy.content.controls[1].controls]
    assert [line.height for line in lines] == [34, 34, 34]
    assert first_assy.content.vertical_alignment == second_assy.content.vertical_alignment == ft.CrossAxisAlignment.CENTER
    assert all(label.height == 26 for line in lines for label in line.controls)
    composite.assy_columns = columns
    composite.ids.value = '1002'
    composite.query.value = ''
    await composite.search()
    filtered = next(g for g in composite.results if g['identifier'] == 'U123')
    number_cell = composite.row_cache[filtered['key']]['core'].controls[0].content.controls[0]
    number_cell.on_click(None)
    dialog = composite.search_match_dialog
    listing = dialog.content.controls[1]
    assert '検索文字列  空欄' in listing.controls[0].controls[1].value
    assert '構成部品表の絞り込み条件に一致' in [line.value for line in listing.controls[1:]]
    dialog.actions[0].on_click(None)
    composite.query.value = '取付金具'
    await composite.search()
    filtered, = composite.results
    assert (filtered['identifier'], filtered['name'], filtered['material']) == ('U123', 'ブラケット', 'SS400')
    composite.query.value = '入力変更後'
    await composite.show_candidates(filtered)
    number_cell = composite.row_cache[filtered['key']]['core'].controls[0].content.controls[0]
    assert number_cell.content.value == '1' and number_cell.tooltip == '検索一致情報'
    number_cell.on_click(None)
    dialog = composite.search_match_dialog
    assert dialog.title.value == '検索一致情報' and dialog.modal
    listing = dialog.content.controls[1]
    assert '検索文字列  取付金具' in listing.controls[0].controls[1].value
    assert listing.controls[1].value == '車番 1002 ／ 元シート ASSY2 ／ 2行'
    assert any(line.value == '元品名  取付金具' for line in listing.controls[1:])
    assert any(line.value == '「取付金具」  元品名  取付金具' for line in listing.controls[1:])
    assert any('1002_製品.xlsx' in line.value for line in listing.controls[1:])
    dialog.content.controls[0].controls[2].on_click(None)
    assert listing.controls[1].value == '車番 1002 ／ 元シート ASSY2 ／ 3行'
    await page.on_keyboard_event(SimpleNamespace(key='ArrowDown'))
    assert composite.active_key == filtered['key'] and not composite.navigating_candidates
    await page.on_keyboard_event(SimpleNamespace(key='Escape'))
    assert composite.search_match_dialog is None and composite.preview_panel.visible
    composite.close_preview()
    composite.query.value = '取付金具'
    await composite.select_all()
    await composite.add_selected()
    assert len(composite.items) == 1
    assert {o['product_id'] for o in composite.items[0]['occurrences']} == {'0001','1002'}
    composite.show_stock()
    number_cell = composite.row_cache[filtered['key']]['core'].controls[0].content.controls[0]
    assert number_cell.on_click is None
    composite.show_results()
    original_parts = deepcopy(composite.items)
    original_results = deepcopy(composite.results)
    composite.tabs.selected_index = 2
    composite.on_tab_change()
    assert composite.sheet_stock.view.visible and not composite.body.visible
    with patch.object(composite_catalog, 'attach_pdfs') as attach:
        await composite.search()
        attach.assert_not_called()
    sheets = composite.sheet_stock
    assert [(row['sheet'], row['hits']) for row in sheets.results] == [('ASSY2', 3)]
    original_sheet = sheets.results[0]
    ordered_samples = [dict(original_sheet, sheet=name, path=path) for name, path in (
        ('ASSY1', 'タイプA/a.xlsx'), ('ASSY1', 'タイプB/a.xlsx'),
        ('ASSY1', 'タイプA/b.xlsx'), ('ASSY2', 'タイプA/a.xlsx'))]
    sheets.replace_results(list(reversed(ordered_samples)))
    assert sheets.results == ordered_samples
    composite.replace_assy_aliases({'ASSY1': 'Z', 'ASSY2': 'A'})
    assert sheets.results == [ordered_samples[-1], *ordered_samples[:-1]]
    assert sheets.list.controls[0].content.controls[3].content.content.value == 'ASSY2'
    saved_items = sheets.items
    sheets.items = [dict(row, selected=index == 3) for index, row in enumerate(ordered_samples)]
    sheets.resort()
    assert [row['sheet'] for row in sheets.items] == ['ASSY2', 'ASSY1', 'ASSY1', 'ASSY1']
    assert [row['selected'] for row in sheets.items] == [True, False, False, False]
    sheets.items = saved_items
    composite.replace_assy_aliases({})
    sheets.replace_results([original_sheet])
    sheet_heading = sheets.heading.content.controls[3]
    sheet_link = sheets.list.controls[0].content.controls[3].content
    assert sheet_heading.alignment == ft.Alignment.CENTER_LEFT
    assert sheet_link.style.alignment == ft.Alignment.CENTER_LEFT
    assert sheets.results_tab.label.controls[1].content.value == '1'
    assert composite.result_tab.label.controls[1].content.value == str(len(original_results))
    assert sheets.stock_tab.label.controls[-1] is sheets.clear_stock_button
    assert composite.stock_tab.label.controls[-1] is composite.clear_stock_button
    assert composite.results == original_results and composite.items == original_parts
    sheets.select_all(True)
    assert sheets.selection_badge.visible and sheets.selection_badge.content.value == '1'
    sheets.add()
    import sheet_stock
    assert sheet_stock.load(sheets.path) == sheets.items
    assert len(sheets.items) == 1 and not sheets.checked
    assert sheets.selection_badge.visible and sheets.selection_badge.content.value == '0'
    assert next(iter(sheets.boxes.values())).disabled
    composite.tabs.selected_index = 3
    composite.on_tab_change()
    assert sheets.in_stock and sheets.export_button.visible
    assert sheets.list.controls[0].content.controls[3].content.style.alignment == sheet_link.style.alignment
    sheets.select_all(False)
    assert not sheets.items[0]['selected']
    sheets.select_all(True)
    scope['output_folder_field'].value = str(destination)
    with patch('sheet_stock_view.export_sheets', return_value=destination/'merged.xlsx') as exported:
        await sheets.export()
        assert exported.call_args.args[0] == sheets.items
        assert 'merged.xlsx' in normal.message.value
    composite.tabs.selected_index = 0
    composite.on_tab_change()
    assert not sheets.view.visible and composite.body.visible
    heading_height = composite.heading_box.height
    await composite.show_candidates(group)
    assert composite.preview_panel.visible and composite.image.visible
    assert composite.preview_button.content == 'PDFプレビューを閉じる'
    assert 'Esc 閉じる' in composite.preview_hint.value
    assert scope['mode_form'].disabled and scope['folder_settings_row'].disabled
    assert not scope['exit_button'].disabled and not scope['reference_actions'].disabled
    assert composite.filters.disabled and composite.tab_bar.disabled and not composite.list.disabled
    assert all(action.disabled for action in composite.list_actions)
    assert all(action.visible for action in composite.list_actions[:3]) and composite.add_button.visible
    assert composite.heading_box.height == heading_height and composite.preview_hint.visible
    assert composite.list_panel.controls[:2] == [composite.preview_hint_strip, composite.heading_box]
    assert composite.preview_hint_strip.content.controls[1] is composite.preview_hint
    assert composite.preview_panel.margin.top == composite.preview_hint_strip.height
    core_heading = composite.heading.controls[0]
    pdf_heading = core_heading.controls[4].content
    assert composite.preview_hint_offset.width == (
        composite.heading_box.padding + 4 * core_heading.spacing + sum(c.width for c in core_heading.controls[:4])
        + pdf_heading.controls[0].width + pdf_heading.spacing)
    assert not composite.preview_button.disabled and not composite.candidates.disabled
    assert await scope['input_focus'].restore_preferred_focus()
    header = scope['header_gestures']
    assert header.on_tap
    composite.key_target.focus.reset_mock()
    await header.on_tap(None)
    composite.key_target.focus.assert_awaited_once()
    assert composite.preview_panel.width > min(660, max(370, (scope['page'].width or 1400) * .35))
    divider = composite.preview_divider
    assert divider.control.visible
    panel_width = composite.preview_panel.width
    divider.control.on_horizontal_drag_start(SimpleNamespace(global_position=SimpleNamespace(x=600)))
    await divider.control.on_horizontal_drag_end(SimpleNamespace(global_position=SimpleNamespace(x=500)))
    assert abs(composite.preview_panel.width - (panel_width + 100)) < 0.01, (panel_width, composite.preview_panel.width)
    assert abs(composite.heading.controls[0].controls[3].width - 64) < 0.01
    assert composite.image.width == composite.preview_panel.width - 16
    assert composite.candidate_index == 0
    divider.adjustment = 10_000
    composite.resize_rows()
    assert core_heading.controls[4].width >= sum(control.width for control in pdf_heading.controls) + pdf_heading.spacing
    divider.adjustment = 0
    composite.resize_rows()
    composite.tabs.selected_index = 1
    composite.on_tab_change()
    assert composite.preview_panel.visible and composite.tabs.selected_index == 0
    await composite.search()
    assert not composite.preview_panel.visible and composite.active_key is None
    assert not composite.preview_divider.control.visible
    assert not scope['mode_form'].disabled and not composite.filters.disabled and not composite.list.disabled
    composite.key_target.focus.reset_mock()
    await header.on_tap(None)
    composite.key_target.focus.assert_not_awaited()
    assert composite.preview_button.content == 'PDFプレビューを表示'
    await composite.show_candidates(group)
    before = deepcopy(composite.items)
    selection = set(composite.selection)
    pdf_heading = composite.heading.controls[0].controls[4].content
    assert pdf_heading.controls[1] is composite.preview_button and pdf_heading.spacing == 14
    assert all(c.style == scope['BUTTON_STYLE_SECONDARY'] for c in composite.list_actions[:3])
    assert composite.add_button.style == scope['BUTTON_STYLE_PRIMARY']
    composite.navigation_focused = False
    await scope['page'].on_keyboard_event(SimpleNamespace(key='Escape'))
    assert not composite.preview_panel.visible and composite.items == before and composite.selection == selection
    assert composite.heading_box.height == heading_height and not composite.preview_hint.visible
    assert all(action.visible for action in composite.list_actions[:3]) and composite.add_button.visible
    assert not composite.remove_button.visible and not composite.export_button.visible
    await composite.show_candidates(group)
    original_stock = deepcopy(normal.items)
    assert composite.candidate_index == 0 and not composite.navigating_candidates
    active_row = composite.row_cache[group['key']]['row']
    assert active_row.bgcolor == composite.candidates.controls[0].bgcolor == ft.Colors.SECONDARY_CONTAINER
    await composite.navigate_key(SimpleNamespace(key='Arrow Right'))
    assert composite.navigating_candidates and composite.candidate_index == 0
    assert composite.candidates.controls[0].bgcolor == ft.Colors.PRIMARY_CONTAINER
    assert active_row.bgcolor == ft.Colors.SECONDARY_CONTAINER
    assert '←→ PDF候補' in composite.preview_hint.value
    await composite.navigate_key(SimpleNamespace(key='ArrowRight'))
    assert composite.active_key == group['key'] and composite.candidate_index == 1
    assert not composite.preview_label.visible
    selected_card = next(c for c in composite.candidates.controls if c.data == 1)
    assert selected_card.content.controls[0].content.value == '（2） ' + Path(group['pdfs'][1]).name
    assert abs(selected_card.left + selected_card.width / 2 - (composite.preview_panel.width - 16) / 2) < 0.01
    assert composite.candidates.controls[0].left < 0
    await composite.navigate_key(SimpleNamespace(key='ArrowRight'))
    assert composite.candidate_index == 1
    await composite.navigate_key(SimpleNamespace(key='ArrowLeft'))
    assert composite.navigating_candidates and composite.candidate_index == 0
    await composite.navigate_key(SimpleNamespace(key='ArrowDown'))
    assert composite.candidate_index == 1
    await composite.navigate_key(SimpleNamespace(key='ArrowUp'))
    assert composite.candidate_index == 0
    await composite.navigate_key(SimpleNamespace(key='ArrowLeft'))
    assert not composite.navigating_candidates and composite.active_key == group['key']
    assert composite.candidates.controls[0].bgcolor == ft.Colors.SECONDARY_CONTAINER
    second_row = next(c for c in composite.candidates.controls if c.data == 1)
    await second_row.content.controls[0].on_click(None)
    assert composite.candidate_index == 1 and composite.navigating_candidates
    assert normal.items == original_stock and composite.selection == selection
    import flet as ft
    with patch.object(scope['external_url_launcher'], 'launch_url', new_callable=AsyncMock) as launch:
        await composite.navigate_key(SimpleNamespace(key='Enter'))
        assert composite.selection == selection.symmetric_difference({group['key']})
        launch.assert_not_awaited()
        await next(card for card in composite.candidates.controls if card.data == 1).content.controls[1].on_click(None)
        launch.assert_awaited_once_with(Path(group['pdfs'][1]).as_uri(), mode=ft.LaunchMode.EXTERNAL_APPLICATION)
    checkbox = composite.row_cache[group['key']]['check']
    checkbox.value = not checkbox.value
    await checkbox.on_change(SimpleNamespace(control=checkbox))
    assert composite.selection == selection
    await composite.show_candidates(dict(group, pdfs=group['pdfs'][:1]))
    await composite.navigate_key(SimpleNamespace(key='ArrowRight'))
    assert composite.candidate_index == 0 and not composite.navigating_candidates
    with patch.object(normal, 'open_pdf', new_callable=AsyncMock) as open_pdf:
        await composite.candidates.controls[0].content.controls[1].on_click(None)
        open_pdf.assert_awaited_once_with(group['pdfs'][0], False)
    many = dict(group, pdfs=[str(destination / (f'{i}-' + '長いファイル名' * 12 + '.pdf')) for i in range(5)])
    with patch.object(composite, 'preview', new_callable=AsyncMock):
        await composite.show_candidates(many)
        assert [card.data for card in composite.candidates.controls] == [0, 1]
        await composite.select_candidate(2)
        previous, active, following = composite.candidates.controls
        assert [card.data for card in (previous, active, following)] == [1, 2, 3]
        assert active.content.controls[0].tooltip == many['pdfs'][2]
        assert previous.left < 0 and following.left + following.width > composite.preview_panel.width
        assert 0 < previous.content.width < active.content.width
        await composite.select_candidate(4)
        assert [card.data for card in composite.candidates.controls] == [3, 4]
    scope['mode_dropdown'].value = 'PDFファイル名'
    scope['on_mode_change'](None)
    scope['mode_dropdown'].value = '複合'
    scope['on_mode_change'](None)
    assert not composite.preview_panel.visible and composite.active_key is None
    assert composite.heading_assy.visible
    composite.show_stock()
    assert composite.tabs.selected_index == 1 and not composite.preview_panel.visible
    assert composite.candidate_index is None and not composite.navigating_candidates
    old_selection = [i["selected"] for i in composite.items]
    await composite.show_candidates(composite.items[0])
    await composite.navigate_key(SimpleNamespace(key='Enter'))
    from composite_stock import load as load_part_stock
    assert load_part_stock(composite.stock_path)[0]['selected'] is not old_selection[0]
    await composite.navigate_key(SimpleNamespace(key='NumpadEnter'))
    composite.close_preview()
    assert [item['selected'] for item in composite.items] == old_selection
    await composite.invert_selection()
    assert [i["selected"] for i in composite.items] == [not x for x in old_selection]
    await composite.invert_selection()
    assert [i["selected"] for i in composite.items] == old_selection
    scope['output_folder_field'].value = str(destination)
    await composite.export()
    assert list(destination.glob('部品一覧_*.xlsx')), scope['message'].value
    with patch.object(composite.launcher, 'launch_url', new_callable=AsyncMock) as open_mock:
        await composite.open_occurrence(group['occurrences'][0])
        open_mock.assert_awaited_once()
        assert open_mock.call_args.args[0].endswith('.lnk')
    previous_message = normal.message.value
    with patch.object(composite_catalog, 'load_filter_choices', side_effect=AssertionError('catalog not reused')) as load_choices:
        await composite.choose_sheets()
        load_choices.assert_not_called()
    assert normal.message.value == previous_message
    chooser = scope['page'].pop_dialog()
    assert chooser.title.value.startswith('ASSY種別')
    options = {f'ASSY{n:02d}' for n in range(52)}
    with (patch.object(composite, 'catalog', SimpleNamespace(sheets=options)),
          patch.object(type(composite.page), 'show_dialog') as show_dialog):
        await composite.choose_sheets()
        listing = show_dialog.call_args.args[0].content.controls[1]
        assert [[len(column.controls) for column in row.controls] for row in listing.controls] == [[10]*5, [2, 0, 0, 0, 0]]
        assert listing.controls[-1].controls[0].controls[-1].label == 'ASSY51'
    # Selection is the entire model, not the current viewport.
    composite.stock_view = False
    composite.results = [dict(group, key=str(i), pdfs=[] if i in (4, 1499) else group['pdfs'])
                         for i in range(1500)]
    await composite.select_all()
    assert len(composite.selection) == 1500 and len(composite.list.controls) == 1500
    row_ids = [id(row) for row in composite.list.controls]
    await composite.invert_selection()
    assert not composite.selection
    assert composite.selection_badge.visible and composite.selection_badge.content.value == '0'
    assert row_ids == [id(row) for row in composite.list.controls]
    await composite.invert_selection()
    assert len(composite.selection) == 1500
    # Row movement changes the preview target, never the output selection.
    composite.set_preview_visibility(False)
    composite.set_active_row(None)
    await composite.navigate_key(SimpleNamespace(key='Arrow Down'))
    assert composite.active_key is None
    composite.scroll_offset = composite.list.controls[0].height + 1
    assert composite.first_visible_index(composite.groups()) == 1
    composite.scroll_offset = 0
    composite.set_preview_visibility(True)
    await composite.navigate_key(SimpleNamespace(key='Arrow Down'))
    assert composite.active_key == '0' and len(composite.selection)==1500
    assert composite.row_cache['0']['row'].bgcolor == ft.Colors.SECONDARY_CONTAINER

    class RowLookupsOnly(dict):
        def items(self):
            raise AssertionError('Moving the preview scanned every cached row')

    with patch.object(composite, 'row_cache', RowLookupsOnly(composite.row_cache)):
        await composite.navigate_key(SimpleNamespace(key='Arrow Down'))
    assert composite.active_key == '1'
    assert composite.row_cache['0']['row'].bgcolor is None
    assert composite.row_cache['1']['row'].bgcolor == ft.Colors.SECONDARY_CONTAINER
    await composite.navigate_key(SimpleNamespace(key='a'))
    assert composite.active_key == '1'
    composite.view.visible = False
    await composite.navigate_key(SimpleNamespace(key='Arrow Down'))
    assert composite.active_key == '1'
    composite.view.visible = True
    composite.navigation_focused = False
    composite.key_target.focus.reset_mock()
    await scope['page'].on_keyboard_event(SimpleNamespace(key='Arrow Down'))
    composite.key_target.focus.assert_awaited_once()
    assert composite.active_key == '2'  # Arrows work after a preview button takes focus.
    composite.navigation_focused = True
    await scope['page'].on_keyboard_event(SimpleNamespace(key='Arrow Down'))
    assert composite.active_key == '3'
    await composite.navigate_key(SimpleNamespace(key='ArrowDown'))
    assert composite.active_key == '5'
    await composite.navigate_key(SimpleNamespace(key='ArrowUp'))
    assert composite.active_key == '3'
    await composite.activate_row('4')
    assert composite.active_key == '4' and not composite.preview_group['pdfs']
    with patch.object(composite, 'groups', return_value=[dict(group, key='4', pdfs=[])]):
        await composite.navigate_key(SimpleNamespace(key='ArrowDown'))
        await composite.navigate_key(SimpleNamespace(key='ArrowUp'))
    assert composite.active_key == '4'
    await composite.navigate_key(SimpleNamespace(key='ArrowDown'))
    assert composite.active_key == '5'
    with patch.object(composite.key_repeat, 'move', new_callable=AsyncMock) as repeated:
        holding = iter([True, True, False])
        await composite.key_repeat.run(SimpleNamespace(key='Arrow Down'),
            composite.key_repeat.sequence, lambda: next(holding))
        assert repeated.await_count == 2
    assert composite.row_cache['0']['number'].value == '1'
    assert composite.row_cache['1499']['number'].value == '1500'
    await composite.activate_row('1499',scroll=True)
    composite.list.scroll_to.assert_awaited()
    assert row_ids == [id(row) for row in composite.list.controls]
    await composite.toggle_preview()
    assert composite.active_key is None and not composite.preview_hint.visible
    assert all(row.bgcolor is None for row in composite.list.controls)
    await composite.navigate_key(SimpleNamespace(key='Arrow Down'))
    assert composite.active_key is None
    # Late preview completion must not reappear after the pane closes.
    started, finish = threading.Event(), threading.Event()
    def delayed(path):
        started.set()
        finish.wait(5)
        return 'late-image'
    with patch.object(normal, 'make_preview', side_effect=delayed):
        pending = asyncio.create_task(composite.show_candidates(composite.results[0]))
        assert await asyncio.to_thread(started.wait, 5)
        await composite.toggle_preview()
        finish.set()
        await pending
        assert not composite.preview_panel.visible and not composite.image.visible
    assert row_ids == [id(row) for row in composite.list.controls]
    normal.index_database = destination/'missing.sqlite'
    await composite.search()
    assert composite.results[0]['pdf_status'] == 'PDF索引未取得'
    # The BOM snapshot must still arrive when the PDF publication is absent.
    publication = destination/'publication'
    publication.mkdir()
    name = 'catalog-' + 'b'*32 + '.sqlite'
    published = publication/name
    published.write_bytes(composite.database.read_bytes())
    with pdf_catalog.connect(published) as db, db:
        db.execute('CREATE TABLE assy_aliases (original_name TEXT PRIMARY KEY, display_name TEXT NOT NULL)')
        db.execute("INSERT INTO assy_aliases VALUES ('架台', '取得後の架台')")
        db.execute("UPDATE workbooks SET folder='タイプC', path='タイプC/1002_製品.xlsx' WHERE id=2")
    pdf_catalog.save_json(publication/'latest.json', dict(file=name, sha256=pdf_catalog.digest(published),
        size=published.stat().st_size, updated=composite_catalog.metadata(published)['updated']))
    before_stock = deepcopy(composite.items)
    composite.folders, composite.sheets = {'タイプA'}, {'架台'}
    assert composite.catalog is not None
    composite.database = destination/'received-bom.sqlite'
    normal.publish_field.value = str(publication)
    await normal.sync_index()
    assert composite.database.exists() and composite.items == before_stock
    assert '取得失敗' not in composite.index_label.value and '失敗' in normal.index_label.value
    assert not composite.results
    assert composite.catalog is None and composite.folders == {'タイプA'} and not composite.sheets
    normal.publish_field.value = ''
    assert not composite.normal.busy()
    with (patch.object(type(composite.page), 'show_dialog') as show_dialog,
          patch.object(type(composite.page), 'pop_dialog')):
        await composite.choose_folders()
        assert 'タイプＣ' in [box.label for box in show_dialog.call_args.args[0].content.controls[1].controls]
        await composite.choose_sheets()
        choices = show_dialog.call_args.args[0].content.controls[1].controls[0].controls[0].controls
        assert {box.label for box in choices} == {'ASSY2', '補助', '取得後の架台'}
        assert composite.catalog is None
        composite.show_stock()
        composite.clear_stock_button.on_click(None)
        dialog = show_dialog.call_args.args[0]
        assert dialog.modal and dialog.title.value == '部品ストックの1件を全削除しますか？'
        dialog.actions[0].on_click(None)
        assert len(composite.items) == 1
        composite.show_sheets(True)
        composite.sheet_stock.clear_stock_button.on_click(None)
        dialog = show_dialog.call_args.args[0]
        assert dialog.title.value == 'シートストックの1件を全削除しますか？'
        await dialog.actions[-1].on_click(None)
        assert not sheet_stock.load(composite.sheet_stock.path)
        assert len(composite.items) == 1
        composite.show_stock()
        composite.clear_stock_button.on_click(None)
        await show_dialog.call_args.args[0].actions[-1].on_click(None)
        assert not composite.items and composite.clear_stock_button.disabled

    from tools.composite_demo import prepare
    lookup_demo = prepare(destination/'pdf-lookup-demo')
    composite.database = lookup_demo/'bom.sqlite'
    normal.index_database = lookup_demo/'pdf.sqlite'
    composite.catalog = None
    composite.clear_conditions()
    composite.show_results()
    composite.query.value = '作図照合'
    await composite.search()
    assert not composite.results
    composite.show_sheets(False)
    with patch.object(pdf_catalog, 'snapshot_paths') as read_pdf_index:
        await composite.search()
        read_pdf_index.assert_not_called()
    assert not composite.sheet_stock.results
    composite.show_results()
    composite.query.value = 'サンプル製品01$'
    await composite.search()
    assert not composite.results
    composite.search_workbook_names.value = True
    await composite.search()
    assert composite.results and all(o['product_id'] == '2001'
                                     for group in composite.results for o in group['occurrences'])
    composite.show_sheets(False)
    await composite.search()
    assert composite.sheet_stock.results and all(row['product_id'] == '2001' for row in composite.sheet_stock.results)
    composite.show_results()
    composite.query.value = '作図照合'
    composite.search_pdf_names.value = True
    await composite.search()
    group, = composite.results
    assert (group['identifier'], group['name']) == ('U8246103-A', '位置決め板')
    assert [Path(path).name for path in group['pdfs']] == ['作図照合サンプル【８２４６１０３】.pdf']
    assert [(o['product_id'], o['sheet']) for o in group['occurrences']] == [('2001', '架台')]
    number_cell = composite.row_cache[group['key']]['core'].controls[0].content.controls[0]
    number_cell.on_click(None)
    dialog = composite.search_match_dialog
    listing = dialog.content.controls[1]
    assert '検索文字列  作図照合' in listing.controls[0].controls[1].value
    assert listing.controls[0].controls[3].value == '構成部品表ファイル名からも検索  使用'
    values = [line.value for line in listing.controls[1:]]
    assert '元品名  位置決め板' in values
    assert '構成部品表に一致' not in values
    assert any('照合番号 8246103  作図照合サンプル【８２４６１０３】.pdf' in value for value in values)
    dialog.actions[0].on_click(None)
    composite.show_sheets(False)
    await composite.search()
    result, = composite.sheet_stock.results
    assert (result['product_id'], result['sheet'], result['hits']) == ('2001', '架台', 1)
    composite.exclude.value = '作図照合サンプル'
    await composite.search()
    assert not composite.sheet_stock.results
    composite.show_results()
    composite.clear_conditions()
    assert not composite.search_pdf_names.value
    assert not composite.search_workbook_names.value
    composite.query.value = 'SS400$'
    composite.ids.value = '0001'
    composite.exclude.value = 'first$'
    await composite.search()
    group, = composite.results
    assert {Path(path).name for path in group['pdfs']} == {'123 first.pdf', '123 second.pdf'}
    composite.search_pdf_names.value = True
    await composite.search()
    group, = composite.results
    assert [Path(path).name for path in group['pdfs']] == ['123 second.pdf']
    composite.search_pdf_names.value = False
    composite.exclude.value = 'SS400$'
    await composite.search()
    assert not composite.results
    composite.show_sheets(False)
    await composite.search()
    assert not composite.sheet_stock.results
    composite.show_results()
    composite.clear_conditions()
    composite.query.value = 'U8246103-A'
    await composite.search()
    group, = composite.results
    assert group['identifier'] == 'U8246103-A' and not group['pdfs']
    composite.search_pdf_names.value = True
    normal.index_database = lookup_demo/'missing-pdf.sqlite'
    await composite.search()
    assert len(composite.results) == 1 and not composite.results[0]['pdfs']
    assert 'PDF索引を利用できません' in normal.message.value

    scope['mode_dropdown'].value = '構成部品表'
    scope['on_mode_change'](None)
    assert scope['result_area'].visible and not composite.view.visible
    assert len(mode_form.controls[0].controls) == 1
    assert [row for row in reference.view.controls[1:] if row.visible] == [bom_row, pdf_row]
    assert reference.texts[1].value == '原本直接参照'
    assert '取得' in composite.sync_status.value
    scope['mode_dropdown'].value = '複合'
    scope['on_mode_change'](None)
    assert composite.search_pdf_names.value and composite.query.value == 'U8246103-A'
    await serialized_row_lifecycle(destination)
    await check_tab_badges(scope, lookup_demo/'pdf.sqlite')
    return ['composite grouping and filters', 'cold BOM pickers, apply, cancel and refreshed snapshot',
            'nested filter dialogs, clear scope and five-column ASSY',
            'search evidence uses the executed query and original occurrence; drawing-number path uses the matched PDF',
            'optional PDF and workbook filename matches in part and sheet results',
            'six tab count badges change for positive counts in both themes',
            'BOM-only ignores PDF exclusions for attachments',
            'missing PDF index keeps BOM matches', 'search mode survives switching views', 'reference order by mode',
            'part stock persistence', 'multiple PDF links',
            'preview toggle', 'PDF candidate keyboard and mouse navigation', '1500 parts select all', 'source sheet dispatch',
            'row reuse on selection and preview toggle', 'results/stock row clicks and keyboard navigation preserve selection',
            'late preview discarded after close', 'distinct workbook ASSY links',
            'serialized row rebuilds remain mutable', 'closed preview clears keyboard target',
            'nanosecond workbook date display', 'research resets preview',
            'dialog restores status', 'visible top row selection', 'navigation focus routing',
            'preview closes across modes', 'Enter and mouse toggle check; PDF icon opens external app',
            'held arrow stops on release']


async def serialized_row_lifecycle(destination):
    """Wire serialization establishes Flet snapshots; a no-op transport misses this bug."""
    import flet as ft
    import msgpack
    from flet.controls.base_control import BaseControl
    from flet.controls.context import _context_page
    from flet.messaging.protocol import MessageAction, configure_encode_object_for_msgpack
    from frozen_selftest import MemoryConnection, Session
    from composite_mode import CompositeMode
    from normal_mode import NormalMode
    encode = configure_encode_object_for_msgpack(BaseControl)
    def pack(value):
        return msgpack.packb(value, default=encode)
    class WireConnection(MemoryConnection):
        def __init__(self):
            super().__init__()
            self.patch_targets = []

        def send_message(self, message):
            pack(message)
            if message.action == MessageAction.PATCH_CONTROL:
                self.patch_targets.append(message.body.id)

    connection = WireConnection()
    session = Session(connection)
    token = _context_page.set(session.page)
    normal = SimpleNamespace(index_database=destination/'unused.sqlite', busy=lambda: False, header=NormalMode.header,
                             make_preview=lambda path: path, open_pdf=AsyncMock())
    try:
        mode = CompositeMode(session.page, normal, stock_path=destination/'lifecycle-stock.json')
        mode.view.visible = True
        mode.key_target.focus = AsyncMock()
        mode.list.scroll_to = AsyncMock()
        open_preview = mode.open_preview
        mode.open_preview = AsyncMock()
        base = dict(identifier='PG123', material='SS400', name='ブラケット', keyword='PG123',
                    pdfs=[], pdf_status='未検出', selected=False,
                    occurrences=[dict(path=str(destination/'1001.xlsx'), sheet='ASSY'+str(i),
                                      product_id='1001', name='ブラケット', row=i) for i in range(4)])
        mode.results = [dict(base,key=str(i)) for i in range(3)]
        mode.render()
        session.page.add(mode.view)
        pack(session.get_page_patch())
        mode.set_active_row('0')
        cached = mode.row_cache['0']
        mode.expand_row('0')
        assert mode.row_cache['0'] is cached
        assert cached['row'].bgcolor == ft.Colors.SECONDARY_CONTAINER
        mode.set_active_row(None)
        assert cached['row'].bgcolor is None
        for index in range(20):
            # A stock change can still rebuild rows and must leave them mutable.
            mode.items = [dict(mode.results[0])] if index % 2 else []
            mode.render()
            session.page.update()
            mode.expand_row('0')
            session.patch_control(mode.list)
            assert all(not hasattr(c['assy'], '_frozen') for c in mode.row_cache.values())
            await mode.toggle_preview()
            session.patch_control(mode.list)
            await mode.toggle_preview()
            session.patch_control(mode.list)
            assert mode.active_key is None
        mode.folders = {'A', 'B'}
        mode.sheets = {'ASSY1', 'ASSY2'}
        mode.specification.selected['maker'] = {'日野', '三菱ふそう'}
        mode.refresh_filter_labels()
        assert mode.folder_filter_button.style is mode.conditions_active_style
        assert mode.assy_filter_button.style is mode.conditions_active_style
        mode.open_conditions()
        maker_chips = mode.condition_controls['maker']
        assert [c.label.value for c in maker_chips.controls] == ['三菱ふそう', '日野']
        maker_chips.controls[0].on_delete(None)
        assert mode.specification.selected['maker'] == {'日野'}
        for field in (mode.query, mode.exclude, mode.ids, mode.start, mode.end):
            field.value = 'previous'
        mode.search_pdf_names.value = True
        mode.clear_specification_choices()
        assert mode.conditions_button.content == '旧車両仕様' and mode.conditions_button.style is None
        assert mode.folders == {'A', 'B'} and mode.sheets == {'ASSY1', 'ASSY2'}
        assert all(field.value == 'previous' for field in (mode.query, mode.exclude, mode.ids, mode.start, mode.end))
        assert mode.search_pdf_names.value
        session.page.pop_dialog()
        mode.clear_conditions()
        assert not mode.folders and not mode.sheets
        assert not any(field.value for field in (mode.query, mode.exclude, mode.ids, mode.start, mode.end))
        assert not mode.search_pdf_names.value
        assert len(mode.results) == 3 and len(mode.items) == 1
        session.page.width = 1200
        mode.resize_rows()
        narrow = mode.assy_columns
        session.page.width = 1920
        mode.resize_rows()
        assert mode.assy_columns > narrow
        for width in (1200, 1920, 2560):
            session.page.width = width
            mode.resize_rows()
            headings = mode.heading.controls[0].controls
            flexible = max(0, width - min(660, max(370, width * 0.35)) - 430)
            previous_pdf = max(224, flexible * 4 / 7 * 0.75)
            previous_name = max(81, flexible * 3 / 7 * 0.54)
            pdf_heading = headings[4].content
            button_space = sum(control.width for control in pdf_heading.controls) + pdf_heading.spacing
            assert headings[3].width == 125
            assert headings[4].width >= button_space
            assert abs(headings[4].width - min(previous_pdf + 83, max(button_space, previous_pdf * 0.8) + 83)) < 0.01
            assert abs(headings[2].width + headings[4].width - (previous_name + previous_pdf + 83)) < 0.01
            for row in mode.row_cache.values():
                assert [cell.width for cell in row['core'].controls] == [cell.width for cell in headings]
        pack(session.get_page_patch())

        mode.expanded_keys.clear()
        mode.results = [
            dict(base, key=str(i), pdfs=[str(destination / f'{i}-{n}.pdf') for n in range(3)], pdf_status='3件')
            for i in range(3)
        ]
        mode.items = [dict(group) for group in mode.results]
        mode.selection = {'0'}
        for show_list in (mode.show_results, mode.show_stock):
            show_list()
            initial_rows = mode.list.controls
            cached = mode.row_cache['0']
            other = mode.row_cache['1']['assy'].content
            collapsed_height = cached['row'].height
            mode.scroll_offset = 35
            mode.selection = {'0'}
            if mode.stock_view:
                mode.items[0]['selected'] = True
            mode.sync_selection()
            session.page.update()
            for source in ('assy', 'pdf'):
                connection.patch_targets.clear()
                button = cached['assy'].content.controls[-1] if source == 'assy' else cached['pdf'].controls[-1]
                await session.dispatch_event(button._i, 'click', None)
                assert connection.patch_targets == [button._i, cached['row']._i]
                assert mode.list.controls is initial_rows and mode.row_cache['0'] is cached
                assert mode.row_cache['1']['assy'].content is other
                assert mode.scroll_offset == 35
                assert cached['check'].value and '0' in mode.expanded_keys
                assert len(cached['pdf'].controls) == 4
                assert cached['pdf'].controls[-1].content == cached['assy'].content.controls[-1].content == '折りたたむ'
                assert cached['row'].height > collapsed_height
                with patch.object(mode, 'open_occurrence', new_callable=AsyncMock) as opened:
                    assy_link = cached['assy'].content.controls[3].content.controls[1].controls[0].controls[0]
                    await session.dispatch_event(assy_link._i, 'click', None)
                    opened.assert_awaited_once_with(base['occurrences'][3])
                collapse = cached['pdf'].controls[-1] if source == 'assy' else cached['assy'].content.controls[-1]
                await session.dispatch_event(collapse._i, 'click', None)
                assert len(cached['pdf'].controls) == 3 and '0' not in mode.expanded_keys
                assert cached['row'].height == collapsed_height and cached['check'].value
            mode.expand_row('0')
            session.page.width = 1200 if mode.stock_view else 1920
            mode.resize_rows()
            session.page.update()
            assert cached['assy'].content.controls[-1].content == '折りたたむ'
            assert cached['row'].height == max(cached['base_height'], cached['assy_height'])
            mode.expand_row('0')
            before = deepcopy(mode.items) if mode.stock_view else set(mode.selection)
            target = mode.row_cache['1']
            row = target['row']
            assert row.on_click is None
            await session.dispatch_event(row._i, 'click', None)
            assert mode.active_key is None and not mode.preview_panel.visible
            await mode.show_candidates(mode.groups()[0])
            mode.set_candidate_navigation(True)
            mode.key_target.focus.reset_mock()
            await session.dispatch_event(row._i, 'click', None)
            mode.key_target.focus.assert_awaited_once()
            assert mode.active_key == '1' and Path(mode.image.src).name == '1-0.pdf'
            assert row.bgcolor == ft.Colors.SECONDARY_CONTAINER and not mode.navigating_candidates
            await mode.navigate_key(SimpleNamespace(key='Arrow Down'))
            assert mode.active_key == '2' and Path(mode.image.src).name == '2-0.pdf'
            await mode.navigate_key(SimpleNamespace(key='Arrow Up'))
            assert mode.active_key == '1' and Path(mode.image.src).name == '1-0.pdf'
            assert before == (mode.items if mode.stock_view else mode.selection)

            links = target['core'].controls[4].content.content.controls[0].controls
            path = mode.groups()[1]['pdfs'][0]
            await session.dispatch_event(links[0]._i, 'click', None)
            normal.open_pdf.assert_awaited_with(path, True)
            await session.dispatch_event(links[1]._i, 'click', None)
            normal.open_pdf.assert_awaited_with(path, False)
            assert mode.active_key == '1'
            check = target['check']
            session.apply_patch(check._i, {'value': True})
            await session.dispatch_event(check._i, 'change', None)
            assert mode.active_key == '1'
            assert mode.row_cache['1']['check'].value
            assert (mode.items[1]['selected'] if mode.stock_view else '1' in mode.selection)

            await mode.toggle_preview()
            assert mode.active_key is None and row.on_click is None and not mode.preview_panel.visible
        mode.show_results()
        mode.expand_row('0')
        mode.replace_results(deepcopy(mode.results))
        assert not mode.expanded_keys and not mode.selection and mode.scroll_offset == 0
        assert len(mode.row_cache['0']['pdf'].controls) == 3

        for in_stock in (False, True):
            groups = [dict(base, key=str(i)) for i in range(5)]
            for index in (1, 3):
                groups[index].update(pdfs=[str(destination / f'{index}.pdf')], pdf_status='1件')
            if in_stock:
                mode.items = groups
                mode.show_stock()
            else:
                mode.replace_results(groups)
            mode.scroll_offset = 0
            await mode.toggle_preview()
            await open_preview(mode.preview_generation)
            assert mode.active_key == '1' and Path(mode.image.src).name == '1.pdf'
            await session.dispatch_event(mode.row_cache['0']['row']._i, 'click', None)
            assert mode.active_key == '0' and not mode.image.visible
            await mode.navigate_key(SimpleNamespace(key='ArrowDown'))
            assert mode.active_key == '1'
            await mode.navigate_key(SimpleNamespace(key='ArrowDown'))
            assert mode.active_key == '3'
            await mode.navigate_key(SimpleNamespace(key='ArrowUp'))
            assert mode.active_key == '1'
            await mode.toggle_preview()

            mode.scroll_offset = sum(mode.row_cache[str(i)]['row'].height for i in range(2)) + 1
            await mode.toggle_preview()
            await open_preview(mode.preview_generation)
            assert mode.active_key == '3' and Path(mode.image.src).name == '3.pdf'
            await mode.toggle_preview()
            mode.scroll_offset = sum(mode.row_cache[str(i)]['row'].height for i in range(4))
            mode.list.scroll_to.reset_mock()
            await mode.toggle_preview()
            await open_preview(mode.preview_generation)
            assert mode.active_key == '3' and Path(mode.image.src).name == '3.pdf'
            mode.list.scroll_to.assert_awaited_once()
            await mode.toggle_preview()

            for group in groups:
                group.update(pdfs=[], pdf_status='未検出')
            mode.render()
            session.page.update()
            mode.scroll_offset = sum(mode.row_cache[str(i)]['row'].height for i in range(2)) + 1
            await mode.toggle_preview()
            await open_preview(mode.preview_generation)
            assert mode.active_key == '2' and not mode.image.visible
            await session.dispatch_event(mode.row_cache['4']['row']._i, 'click', None)
            await mode.navigate_key(SimpleNamespace(key='ArrowUp'))
            assert mode.active_key == '4' and not mode.image.visible
            await mode.toggle_preview()
    finally:
        session.close()
        _context_page.reset(token)


async def run():
    from flet.controls.base_control import BaseControl
    from flet.messaging.protocol import configure_encode_object_for_msgpack
    import msgpack
    import pdf_catalog
    from composite_demo import select_demo

    root = Path(__file__).resolve().parents[1]
    app = load('composite_test_app',root/'main.py')
    helper = load('composite_test_helper',root/'tools/frozen_selftest.py')
    encode = configure_encode_object_for_msgpack(BaseControl)

    class PackedConnection(helper.MemoryConnection):
        serialize = True

        def send_message(self, message):
            if self.serialize:
                msgpack.packb([message.action, message.body], default=encode, use_bin_type=True)

    with tempfile.TemporaryDirectory(prefix='composite-ui-') as directory:
        previous = Path.cwd()
        storage = Path(directory) / 'samples'
        sample = select_demo(storage, new=True)
        os.chdir(sample)
        connection = PackedConnection()
        session = helper.Session(connection)
        session.start_updates_scheduler()
        msgpack.packb(session.get_page_patch(), default=encode, use_bin_type=True)
        token = helper._context_page.set(session.page)
        scope = {}
        old = sys.getprofile()
        def capture(frame,event,arg):
            if event == 'return' and frame.f_code is app.main.__code__:
                scope.update(frame.f_locals)
        try:
            focus_requested = asyncio.Event()
            sync_started = asyncio.Event()
            sync_finished = asyncio.Event()
            release_sync = threading.Event()
            loop = asyncio.get_running_loop()
            sync_pdf_index = pdf_catalog.sync

            def slow_sync(*args, **kwargs):
                loop.call_soon_threadsafe(sync_started.set)
                if not release_sync.wait(5):
                    raise AssertionError('startup sync was not released by the test')
                return sync_pdf_index(*args, **kwargs)

            async def record_focus(field):
                assert field.page is session.page
                focus_requested.set()

            with (patch.object(app.ft.TextField, 'focus', autospec=True, side_effect=record_focus) as focus,
                  patch.dict(os.environ, {'LOCALAPPDATA': str(sample / 'local')}),
                  patch.object(pdf_catalog, 'sync', side_effect=slow_sync)):
                try:
                    sys.setprofile(capture)
                    app.main(session.page)
                    sys.setprofile(old)
                    composite = scope['composite_mode']
                    normal = scope['normal_mode']
                    refresh_after_sync = normal.on_sync_finished

                    async def after_sync():
                        await refresh_after_sync()
                        sync_finished.set()

                    normal.on_sync_finished = after_sync
                    assert composite.view.visible and composite.query.label == '検索文字列'
                    await asyncio.wait_for(focus_requested.wait(), timeout=1)
                    focus.assert_awaited_once_with(composite.query)
                    await asyncio.wait_for(sync_started.wait(), timeout=2)
                    assert normal.busy() and composite.search_button.disabled
                    assert not composite.search_controls.disabled and not composite.query.disabled
                    composite.query.value = '8246103$'
                    composite.exclude.on_focus(None)
                finally:
                    release_sync.set()
                await asyncio.wait_for(sync_finished.wait(), timeout=4)
                assert not normal.busy() and not composite.search_button.disabled
                assert composite.query.value == '8246103$' and scope['input_focus'].active is composite.exclude
                focus.assert_awaited_once_with(composite.query)
                composite.query.value = ''

                focus.reset_mock()
                focus_requested.clear()
                for mode in ('構成部品表', '複合', '構成部品表', '複合'):
                    scope['mode_dropdown'].value = mode
                    scope['on_mode_change'](None)
                await asyncio.wait_for(focus_requested.wait(), timeout=1)
                focus.assert_awaited_once_with(composite.query)

                scope['mode_dropdown'].value = 'PDFファイル名'
                normal.focus = AsyncMock()
                scope['on_mode_change'](None)
                saved_sample = select_demo(storage)
                assert saved_sample == sample
                assert json.loads((saved_sample / 'config.json').read_text(encoding='utf-8'))['search_mode'] == 'PDFファイル名'
                new_sample = select_demo(storage, new=True)
                assert new_sample != sample
                assert json.loads((new_sample / 'config.json').read_text(encoding='utf-8'))['search_mode'] == '複合'

            connection.serialize = False
            print('PASS:', await exercise(scope,Path(directory)))
        finally:
            sys.setprofile(old)
            session.close()
            helper._context_page.reset(token)
            os.chdir(previous)


if __name__ == '__main__':
    asyncio.run(run())
