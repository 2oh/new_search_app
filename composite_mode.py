"""Composite search: row filters, part grouping, optional PDF preview and stock."""
import asyncio
import sqlite3
import tempfile
from collections import defaultdict
from copy import deepcopy
from datetime import datetime
from pathlib import Path

import flet as ft
import composite_catalog as catalog
import composite_stock as stock
from composite_desktop import create_sheet_shortcut
from composite_export import export_parts
from composite_matches import match_dialog
import pdf_catalog
import specification_catalog
from specification_filters import SpecificationFilters, choose_values
from part_rules import DEFAULT_RULES
from update_age import format_updated
from composite_rows import CompositeRows
from normal_search import SearchLimitExceeded
from search_help import EXCLUDE_HINT, INCLUDE_HINT
from preview_layout import HINT_HEIGHT, TOOLBAR_HEIGHT, PreviewOpening
from sheet_stock_view import SheetStockView
from stock_delete_dialog import confirm_stock_removal

SHOW_PDF_PREVIEW = 'PDFプレビューを表示'
HIDE_PDF_PREVIEW = 'PDFプレビューを閉じる'
PDF_CANDIDATE_HEIGHT = 44
PART_RESULT_LIMIT = 200
SHEET_RESULT_LIMIT = 100
HALFWIDTH_INPUT = str.maketrans('０１２３４５６７８９，－Ｗ　', '0123456789,-W ')


def folder_filter_labels(folders):
    labels = defaultdict(set)
    for folder in folders:
        labels[catalog.display_bom_folder(folder)].add(folder)
    return labels


class CompositeMode(CompositeRows):
    def __init__(self, page, normal, *, database=None, stock_path='part_stock.json', rules=DEFAULT_RULES,
                 button_style=None, selection_style=None, specification_database=None):
        self.page, self.normal = page, normal
        self.rules = rules
        self.launcher = ft.UrlLauncher()
        self.launch_directory = tempfile.TemporaryDirectory(prefix='part-sheet-launch-')
        self.database = Path(database) if database else normal.index_database.with_name('bom_catalog.sqlite')
        self.specification_database = (Path(specification_database) if specification_database else
                                       self.database.with_name('specification_catalog.sqlite'))
        self.stock_path = Path(stock_path)
        self.results, self.selection, self.items = [], set(), []
        self.search_evidence = self.search_match_dialog = None
        self.catalog = None
        try:
            self.assy_aliases = catalog.load_assy_aliases(self.database)
        except Exception:
            # Keep the mode available if the local DB has to be acquired again.
            self.assy_aliases = {}
        try:
            self.vehicle_specs = specification_catalog.vehicle_details(self.specification_database)
        except (OSError, ValueError, sqlite3.Error):
            self.vehicle_specs = {}
        self.load_error = ''
        try:
            self.items = stock.load(self.stock_path)
        except Exception as exc:
            self.load_error = f'部品ストックを読み込めません。元データを保護するため変更を停止します：{exc}'
        self.folders, self.sheets = set(), set()
        self.stock_view = False
        self.active_tab = 0
        self.sheet_stock = SheetStockView(self, self.stock_path.with_name('sheet_stock.json'),
            button_style=button_style, selection_style=selection_style)
        self.activation_generation = 0
        self.preview_generation = 0
        self.preview_opening = PreviewOpening(page)
        self.preview_group = None
        self.preview_lock = asyncio.Lock()
        self.candidate_index = None
        self.navigating_candidates = False
        self.opening_candidate = False
        self.on_preview_visibility = None
        self.index_label = ft.Text(size=12, max_lines=3, overflow=ft.TextOverflow.ELLIPSIS)
        self.sync_status = ft.Text(size=12, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS)
        self.refresh_index_label()
        self.query = ft.TextField(label='検索文字列', hint_text=INCLUDE_HINT, expand=True, on_submit=self.search)
        self.exclude = ft.TextField(label='除く文字列', hint_text=EXCLUDE_HINT, expand=True, on_submit=self.search)
        self.search_pdf_names = ft.Checkbox(label='PDFファイル名からも検索', value=False, width=200)
        self.search_workbook_names = ft.Checkbox(label='構成部品表ファイル名からも検索', value=False, width=228)
        self.progress = ft.ProgressBar(value=None, visible=False, width=140)
        self.search_button = ft.Button('検索', width=76, on_click=self.search)
        self.clear_button = ft.OutlinedButton('条件クリア', on_click=self.clear_conditions)
        self.ids = ft.TextField(label='車番', hint_text='0001, 1002', on_submit=self.search)
        self.start = ft.TextField(label='更新日・開始', hint_text='YYYY-MM-DD', tooltip='元Excelの更新日・開始',
                                  text_size=13, content_padding=ft.Padding.symmetric(horizontal=6, vertical=10),
                                  on_submit=self.search)
        self.end = ft.TextField(label='更新日・終了', hint_text='YYYY-MM-DD', tooltip='元Excelの更新日・終了',
                                text_size=13, content_padding=ft.Padding.symmetric(horizontal=6, vertical=10),
                                on_submit=self.search)
        self.specification = SpecificationFilters(self, self.specification_database)
        self.condition_controls = {}
        self.folder_filter_button = ft.OutlinedButton('架装種別', on_click=self.choose_folders, width=108)
        self.assy_filter_button = ft.OutlinedButton('ASSY種別', on_click=self.choose_sheets, width=144)
        self.conditions_button = ft.OutlinedButton('旧車両仕様', on_click=self.open_conditions, width=164)
        self.new_specification_button = ft.OutlinedButton('新車両仕様', disabled=True, width=164)
        self.conditions_active_style = ft.ButtonStyle(
            bgcolor={ft.ControlState.DEFAULT: ft.Colors.AMBER_400, ft.ControlState.HOVERED: ft.Colors.AMBER_300},
            color=ft.Colors.BLACK)
        self.filter_fields = ft.Row([self.ids, self.start, self.end, self.search_pdf_names, self.search_workbook_names],
                                    spacing=6)
        self.filter_actions = ft.Row([self.folder_filter_button, self.assy_filter_button,
                                      self.conditions_button, self.new_specification_button], spacing=6, wrap=True)
        self.filters = ft.Container(ft.Column([self.filter_fields, self.filter_actions], spacing=6))
        self.resize_filter_row(400)
        self.search_controls = ft.Column([ft.Row([self.query]), ft.Row([self.exclude])], spacing=6, expand=True)
        self.preview_button = ft.OutlinedButton(SHOW_PDF_PREVIEW, on_click=self.toggle_preview, width=144, height=34,
            style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=8), text_style=ft.TextStyle(size=13)))
        self.preview_hint = ft.Text('↑↓／クリック 部品 ｜ Esc 閉じる', size=12, visible=False)
        result_label = normal.header('部品検索結果', 0, ft.Colors.PRIMARY)
        result_label.tight = True
        self.result_tab = ft.Tab(label=result_label)
        self.add_button = ft.Button('部品ストックへ追加', on_click=self.add_selected, style=button_style)
        self.remove_button = ft.TextButton('選択部品を削除', on_click=lambda e: self.confirm_stock_delete(), visible=False)
        self.clear_stock_button = ft.TextButton('全削除', on_click=lambda e: self.confirm_stock_delete(all_items=True),
                                               tooltip='部品ストックを全削除')
        stock_label = normal.header('部品ストック', 0, ft.Colors.PRIMARY)
        stock_label.tight = True
        stock_label.controls.append(self.clear_stock_button)
        self.stock_tab = ft.Tab(label=stock_label)
        self.export_button = ft.Button('部品一覧Excel出力', on_click=self.export, visible=False)
        self.list_actions = [ft.Button('全選択', on_click=self.select_all, style=selection_style),
            ft.Button('全解除', on_click=self.select_none, style=selection_style),
            ft.Button('選択を反転', on_click=self.invert_selection, style=selection_style),
            self.add_button, self.remove_button, self.export_button]
        self.toolbar_actions = ft.Row(self.list_actions.copy(),
            alignment=ft.MainAxisAlignment.END, wrap=True)
        self.status_slot = ft.Container(expand=True, alignment=ft.Alignment.CENTER_LEFT)
        self.toolbar = ft.Row([self.status_slot, self.toolbar_actions, self.sheet_stock.toolbar],
                              height=TOOLBAR_HEIGHT, spacing=8)
        self.list = ft.ListView(expand=True, spacing=0, build_controls_on_demand=True)
        self.image = ft.Image(src='', fit=ft.BoxFit.CONTAIN, width=400, expand=True, visible=False)
        self.preview_label = ft.Text('↑↓または行クリックで表示する部品を選べます', color=ft.Colors.PRIMARY, selectable=True)
        self.candidates = ft.Stack(height=PDF_CANDIDATE_HEIGHT, clip_behavior=ft.ClipBehavior.HARD_EDGE, visible=False)
        self.preview_panel = ft.Container(ft.Column([
            self.preview_label, self.candidates, self.image,
        ], expand=True), width=420, padding=8, margin=ft.Margin.only(top=HINT_HEIGHT),
            bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST, visible=False)
        self.init_rows()
        self.render()

    def message(self, text):
        self.normal.message.value = text
        self.page.update()

    def refresh_index_label(self):
        self.bom_root = None
        try:
            info = catalog.metadata(self.database)
            self.bom_root = Path(info['root'])
            updated = format_updated(info['updated'])
            self.index_label.value = f'構成部品表：{updated}'
        except Exception:
            self.index_label.value = '構成部品表DBは未取得です'
        self.index_label.tooltip = self.index_label.value

    async def sync_index(self, folder):
        try:
            changed = await asyncio.to_thread(catalog.sync, folder, self.database)
        except Exception as exc:
            self.refresh_index_label()
            status = f'構成部品表の取得失敗（既存DBは保持）：{exc}'
            self.index_label.value += ' / 取得失敗'
            self.index_label.tooltip = status
        else:
            self.refresh_index_label()
            status = '構成部品表の最新データを取得しました' if changed else '配信済みの最新版と一致'
            if changed:
                self.catalog = None
                self.results, self.selection = [], set()
                self.search_evidence = None
                self.sheet_stock.replace_results([])
                self.clear_preview()
                try:
                    aliases = await asyncio.to_thread(catalog.load_assy_aliases, self.database)
                except Exception as exc:
                    status += f'（ASSY名対応表を条件設定または検索時に再読込します：{exc}）'
                else:
                    if self.replace_assy_aliases(aliases):
                        status += '（対象ASSYの選択を解除しました）'
        self.sync_status.value = status
        self.sync_status.tooltip = status
        self.render()
        return status

    def pdf_updated(self):
        self.results, self.selection = [], set()
        self.search_evidence = None
        self.clear_preview()
        self.render()

    async def sync_sources(self, folder):
        await self.sync_index(folder)
        try:
            changed = await asyncio.to_thread(specification_catalog.sync, folder, self.specification_database)
            if changed:
                self.vehicle_specs = await asyncio.to_thread(
                    specification_catalog.vehicle_details, self.specification_database)
                self.row_cache.clear()
                self.render()
        except Exception as exc:
            return f'仕様DBを取得できませんでした（前回のDBを保持）：{exc}'
        finally:
            self.specification.refresh()
        return ''

    def activate(self, active):
        self.activation_generation += 1
        if not active:
            self.close_search_match_dialog()
        if not active and (self.preview_panel.visible or self.preview_opening.button is not None):
            self.close_preview()
            self.resize_rows()
        self.view.visible = active
        self.preview_generation += 1
        if active:
            self.refresh_index_label()
            self.normal.refresh_index_label()
            self.normal.message.value = self.load_error or '構成部品表の明細を検索し、品番／PG＋材料でまとめます'

    async def focus_search(self, generation):
        if (generation == self.activation_generation and self.view.visible
                and not self.normal.busy() and not self.query.disabled and not self.preview_panel.visible):
            await self.query.focus()

    async def ensure_catalog(self):
        if self.catalog is None:
            self.catalog = await asyncio.to_thread(catalog.Catalog, self.database, self.rules)
            if self.catalog.assy_aliases != self.assy_aliases:
                self.replace_assy_aliases(self.catalog.assy_aliases)
                self.render()
        return self.catalog

    def replace_assy_aliases(self, aliases):
        if aliases == self.assy_aliases:
            return False
        self.assy_aliases = aliases
        self.sheet_stock.resort()
        cleared = bool(self.sheets)
        self.sheets.clear()
        self.refresh_filter_labels()
        self.row_cache.clear()
        return cleared

    async def choose_folders(self, event=None):
        await self.choose('folders', '架装種別')

    async def choose_sheets(self, event=None):
        await self.choose('sheets', 'ASSY種別')

    def resize_filter_row(self, right_edge, left_edge=0):
        vehicle_width, date_width = 130, 150
        field_width = (vehicle_width + 2 * date_width + self.search_pdf_names.width
                       + self.search_workbook_names.width + 4 * self.filter_fields.spacing)
        action_width = sum(button.width for button in self.filter_actions.controls) + 3 * self.filter_actions.spacing
        self.filters.width = max(right_edge, left_edge + max(field_width, action_width))
        self.filters.padding = ft.Padding.only(left=left_edge)
        self.ids.width = vehicle_width + min(60, self.filters.width - left_edge - field_width)
        self.start.width = self.end.width = date_width

    def open_conditions(self, event=None):
        if self.normal.busy() or self.preview_panel.visible:
            return
        controls = {}
        self.condition_controls = controls
        has_specification = self.specification.database.is_file()

        def field_row(key, title, handler, *, disabled=False):
            labels = ft.Row(wrap=True, spacing=4, run_spacing=4, expand=True)
            controls[key] = labels
            return ft.Row([ft.OutlinedButton(title, width=200, on_click=handler, disabled=disabled), labels],
                          spacing=8, vertical_alignment=ft.CrossAxisAlignment.START)

        def specification_handler(field):
            async def pick(event):
                await self.specification.choose(field)
            return pick

        def dismissed(event=None):
            if self.condition_controls is controls:
                self.condition_controls = {}

        def close(event):
            dismissed()
            self.page.pop_dialog()

        rows = []
        if not has_specification:
            rows.append(ft.Text('旧車両仕様のDBは未取得です。配信後に「最新データ取得」を実行してください。', size=12))
        fields = specification_catalog.FIELDS
        display_order = dict.fromkeys(('customer', 'maker', 'model', 'emissions', 'model_code', *fields))
        rows.extend(field_row(field, fields[field], specification_handler(field), disabled=not has_specification)
                    for field in display_order if field != 'body_type')
        self.refresh_filter_labels()
        width = min(1100, max(420, (self.page.width or 1400) - 140))
        height = min(620, max(210, (self.page.height or 800) - 210))
        self.page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text('旧車両仕様'), on_dismiss=dismissed,
            content=ft.Column(rows, width=width, height=height, spacing=6, scroll=ft.ScrollMode.AUTO),
            actions=[ft.TextButton('絞り込みをクリア', on_click=self.clear_specification_choices),
                     ft.Button('閉じる', on_click=close)]))

    def clear_conditions(self, event=None):
        if self.normal.busy() or self.preview_panel.visible:
            return
        for field in (self.query, self.exclude, self.ids, self.start, self.end):
            field.value = ''
        self.search_pdf_names.value = False
        self.search_workbook_names.value = False
        self.clear_filter_choices()

    def clear_filter_choices(self, event=None):
        if self.normal.busy() or self.preview_panel.visible:
            return
        self.folders.clear()
        self.sheets.clear()
        self.clear_specification_choices()

    def clear_specification_choices(self, event=None):
        if self.normal.busy() or self.preview_panel.visible:
            return
        self.specification.clear()
        self.refresh_filter_labels()
        self.page.update()

    def refresh_filter_labels(self):
        fields = self.specification.selected
        self.folder_filter_button.style = self.conditions_active_style if self.folders else None
        self.assy_filter_button.style = self.conditions_active_style if self.sheets else None
        self.conditions_button.style = self.conditions_active_style if fields else None
        for key, labels in self.condition_controls.items():
            values = fields.get(key, set())

            def remove(event, field=key, choice_set=values, value=None):
                choice_set.discard(value)
                if not choice_set:
                    self.specification.selected.pop(field, None)
                self.refresh_filter_labels()
                self.page.update()
            labels.controls = [ft.Chip(label=ft.Text(value or '（直下）', size=13),
                on_delete=lambda e, value=value, remove=remove: remove(e, value=value))
                for value in specification_catalog.sort_options(key, values)]
            labels.visible = bool(values)

    async def choose(self, attribute, title):
        if self.normal.busy() or self.preview_panel.visible:
            return
        previous_message = self.normal.message.value
        failed = False
        self.normal.set_busy(True, '選択肢を読み込んでいます…')
        self.page.update()
        try:
            choices = self.catalog
            if choices is None:
                choices = await asyncio.to_thread(catalog.load_filter_choices, self.database)
                if choices.assy_aliases != self.assy_aliases:
                    self.replace_assy_aliases(choices.assy_aliases)
                    self.render()
            selected = getattr(self, attribute)
            options = set(getattr(choices, attribute)) | selected
        except Exception as exc:
            failed = True
            self.message(f'構成部品表DBを読み込めません：{exc}')
            return
        finally:
            self.normal.set_busy(False)
            if not failed:
                self.normal.message.value = previous_message
            self.page.update()
        if attribute == 'folders':
            folders_by_label = folder_filter_labels(options)
            options = folders_by_label.keys()
            selected = {catalog.display_bom_folder(folder) for folder in selected}

        def apply(values):
            if attribute == 'folders':
                values = {folder for value in values for folder in folders_by_label[value]}
            setattr(self, attribute, values)
            self.refresh_filter_labels()
        choose_values(self.page, title, sorted(options), selected, apply,
                      max_columns=5 if attribute == 'sheets' else 1,
                      fold=catalog.normalized if attribute == 'folders' else str.casefold)

    async def search(self, event=None):
        if self.normal.busy():
            return
        self.close_preview()
        sheet_search = self.active_tab >= 2
        if not (self.folders or self.sheets or self.specification.selected or
                any((field.value or '').strip() for field in
                    (self.query, self.exclude, self.ids, self.start, self.end))):
            if sheet_search:
                self.sheet_stock.replace_results([])
                self.show_sheets(False)
            else:
                self.replace_results([])
            self.message('検索条件を入力してください')
            self.page.update()
            return
        search_pdf_names = self.search_pdf_names.value
        search_workbook_names = self.search_workbook_names.value
        self.message('検索しています…')
        self.progress.visible = True
        self.progress.value = None
        self.normal.set_busy(True, '構成部品表DBを読み込んでいます…')
        self.page.update()
        list_replaced = False
        try:
            model = await self.ensure_catalog()
            conditions = dict(contains=self.query.value or '', excludes=self.exclude.value or '',
                              workbook_names=search_workbook_names,
                              folders=set(self.folders), sheets=set(self.sheets),
                              ids=(self.ids.value or '').translate(HALFWIDTH_INPUT),
                              start=(self.start.value or '').translate(HALFWIDTH_INPUT),
                              end=(self.end.value or '').translate(HALFWIDTH_INPUT))
            if self.specification.selected:
                selected = {field: set(values) for field, values in self.specification.selected.items()}
                conditions['vehicles'] = await asyncio.to_thread(
                    specification_catalog.matching_vehicles, self.specification_database, selected)
            def run(report):
                search_rows = model.search_sheets if sheet_search else model.search
                limit = SHEET_RESULT_LIMIT if sheet_search else PART_RESULT_LIMIT
                search_options = dict(conditions, progress=report, max_results=limit)
                evidence = None
                if not sheet_search:
                    evidence = catalog.PartSearchEvidence(model.info['root'], conditions['contains'],
                                                         conditions['excludes'], search_pdf_names,
                                                         workbook_names=search_workbook_names)
                    search_options['evidence'] = evidence
                # When PDF filename search is off, assemble BOM results before fetching attachments.
                rows = None if search_pdf_names else search_rows(**search_options)
                paths, pdfs_by_number = None, None
                warning = ''
                if not sheet_search or (search_pdf_names and conditions['contains'].strip()):
                    report(('PDF索引を読み込んでいます…', None))
                    try:
                        _, paths = pdf_catalog.snapshot_paths(self.normal.index_database)
                    except Exception as exc:
                        warning = f'PDF索引を利用できません：{exc}'
                    else:
                        if search_pdf_names:
                            paths, pdfs_by_number = catalog.prepare_pdf_search(
                                paths, contains=conditions['contains'], excludes=conditions['excludes'], progress=report)
                            if evidence is not None:
                                evidence.pdf_available = True
                if rows is None:
                    rows = search_rows(**search_options, pdfs_by_number=pdfs_by_number)
                if not sheet_search and paths is not None:
                    catalog.attach_pdfs(rows, paths, progress=report)
                return rows, f' / {warning}' if warning else '', evidence

            rows, warning, evidence = await self.run_search_worker(run)
            if sheet_search:
                self.sheet_stock.replace_results(rows)
                self.show_sheets(False)
                self.message(f'検索結果：{len(rows)}シート{warning}')
                return
            self.message('検索結果を表示しています…')
            self.replace_results(rows, evidence=evidence)
            list_replaced = True
            self.message(f'検索結果：{len(self.results)}部品{warning}')
        except SearchLimitExceeded as exc:
            if sheet_search:
                self.sheet_stock.replace_results([])
                self.show_sheets(False)
            else:
                self.replace_results([])
                list_replaced = True
            self.message(str(exc))
        except Exception as exc:
            self.message(f'検索できません：{exc}')
        finally:
            self.progress.visible = False
            self.normal.set_busy(False)
            self.page.update()
            if self.view.visible and list_replaced:
                await self.list.scroll_to(offset=0)
                await self.focus_navigation()

    def replace_results(self, groups, *, evidence=None):
        self.results, self.selection = groups, set()
        self.search_evidence = evidence
        self.set_active_row(None)
        self.expanded_keys.clear()
        self.stock_view = False
        self.set_active_tab(0)
        self.scroll_offset = 0
        self.clear_preview()
        self.render()

    def show_search_match_dialog(self, key):
        evidence = self.search_evidence
        if (self.active_tab != 0 or self.stock_view or not self.view.visible or self.normal.busy()
                or self.search_match_dialog is not None or evidence is None or key not in evidence.rows):
            return
        cached = self.row_cache.get(key)
        if cached is None:
            return
        self.key_repeat.stop()
        def dismissed(event):
            self.finish_search_match_dialog(dialog)

        dialog = match_dialog(self.page, evidence, cached['group'], cached['number'].value,
                              self.close_search_match_dialog, dismissed)
        self.search_match_dialog = dialog
        self.page.show_dialog(dialog)

    def finish_search_match_dialog(self, dialog):
        if self.search_match_dialog is not dialog:
            return
        self.search_match_dialog = None
        self.page.run_task(self.focus_navigation)

    def close_search_match_dialog(self, event=None):
        dialog = self.search_match_dialog
        if dialog is not None:
            self.page.pop_dialog()
            self.finish_search_match_dialog(dialog)

    async def run_search_worker(self, worker):
        import queue
        updates = queue.SimpleQueue()
        def report(update):
            updates.put(update)
        async def display():
            while True:
                await asyncio.sleep(0.1)
                latest = None
                while not updates.empty():
                    latest = updates.get_nowait()
                if latest:
                    self.normal.message.value, self.progress.value = latest
                    self.page.update()
        task = asyncio.create_task(display())
        try:
            return await asyncio.to_thread(worker, report)
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    def show_results(self, event=None):
        self.stock_view = False
        self.set_active_tab(0)
        self.close_preview()
        self.render()
        self.page.update()

    def show_stock(self, event=None):
        self.stock_view = True
        self.set_active_tab(1)
        self.close_preview()
        self.render()
        self.page.update()

    def set_active_tab(self, index):
        self.active_tab = self.tabs.selected_index = index
        self.update_clear_stock_action()
        self.sheet_stock.view.visible = index >= 2
        self.sheet_stock.toolbar.visible = index >= 2
        self.toolbar_actions.visible = self.body.visible = index < 2

    def show_sheets(self, in_stock):
        self.close_preview()
        self.set_active_tab(3 if in_stock else 2)
        self.sheet_stock.open(in_stock)
        self.page.update()

    def on_tab_change(self, event=None):
        if self.preview_panel.visible or self.normal.busy():
            self.tabs.selected_index = self.active_tab
            self.page.update()
            return
        index = self.tabs.selected_index
        if index >= 2:
            self.show_sheets(index == 3)
            return
        if index == 1:
            self.show_stock()
        else:
            self.show_results()
        self.scroll_offset = 0
        self.page.run_task(self.reset_list_focus)

    async def reset_list_focus(self):
        await self.list.scroll_to(offset=0)
        await self.focus_navigation()

    async def commit(self, items):
        if self.load_error:
            self.message(self.load_error)
            return False
        try:
            # Small local atomic write; serialize UI mutations before yielding.
            stock.save(self.stock_path, items)
            self.items = items
            self.render()
            self.page.update()
        except Exception as exc:
            self.message(f'部品ストックを保存できません：{exc}')
            return False
        await self.focus_navigation()
        return True

    async def add_selected(self, event=None):
        if self.normal.busy():
            return
        groups = [g for g in self.results if g['key'] in self.selection]
        if not groups:
            self.message('追加する部品を選択してください')
            return
        if await self.commit(stock.add(self.items, groups)):
            self.message(f'{len(groups)}部品を部品ストックへ追加しました')

    async def select_all(self, event=None):
        await self.set_selection(True)

    async def select_none(self, event=None):
        await self.set_selection(False)

    async def invert_selection(self, event=None):
        await self.set_selection(None)

    async def set_selection(self, value):
        if self.normal.busy():
            return
        if self.stock_view:
            await self.commit([dict(item, selected=(not item['selected'] if value is None else value)) for item in self.items])
        else:
            keys = {g['key'] for g in self.results}
            self.selection = keys - self.selection if value is None else (keys if value else set())
            self.render()
            self.page.update()

        await self.focus_navigation()

    async def set_row_checked(self, key, value):
        if self.normal.busy():
            return
        if self.stock_view:
            if not await self.commit([dict(item, selected=value) if item['key'] == key else item for item in self.items]):
                self.sync_selection()
                self.page.update()
        else:
            self.selection.add(key) if value else self.selection.discard(key)
            self.sync_selection()
            self.page.update()
        await self.focus_navigation()

    def update_clear_stock_action(self):
        locked = self.normal.busy() or self.preview_panel.visible
        self.clear_stock_button.disabled = bool(locked or self.load_error or not self.items)
        self.sheet_stock.clear_stock_button.disabled = bool(locked or self.sheet_stock.load_error or not self.sheet_stock.items)

    def confirm_stock_delete(self, *, all_items=False):
        if self.normal.busy() or self.preview_panel.visible or self.load_error:
            return
        keys = {item['key'] for item in self.items if all_items or item['selected']}
        async def apply():
            if await self.commit([item for item in self.items if item['key'] not in keys]):
                self.clear_preview()
                self.page.update()
        if keys:
            confirm_stock_removal(self.page, '部品ストック', len(keys), all_items, apply)

    async def move(self, key, offset):
        if self.normal.busy() or self.preview_panel.visible:
            return
        items = deepcopy(self.items)
        index = next(i for i, item in enumerate(items) if item['key'] == key)
        other = index + offset
        if 0 <= other < len(items):
            items[index], items[other] = items[other], items[index]
            await self.commit(items)

    def clear_preview(self):
        self.preview_generation += 1
        self.preview_group = None
        self.candidate_index = None
        self.navigating_candidates = False
        self.candidates.controls = []
        self.candidates.visible = False
        self.preview_hint.value = '↑↓／クリック 部品 ｜ Esc 閉じる'
        self.image.visible = False
        self.preview_label.value = '↑↓でプレビューする部品を移動できます'
        self.preview_label.visible = True

    def set_preview_visibility(self, visible):
        if self.preview_panel.visible == visible:
            return
        self.preview_panel.visible = visible
        self.preview_divider.set_visible(visible)
        for cached in self.row_cache.values():
            cached['row'].on_click = cached['activate'] if visible else None
        self.filters.disabled = visible
        self.tab_bar.disabled = visible
        self.update_clear_stock_action()
        for action in self.list_actions:
            action.disabled = visible
        if self.on_preview_visibility is not None:
            self.on_preview_visibility(visible)

    def update_list_actions(self):
        self.add_button.visible = not self.stock_view
        self.remove_button.visible = self.export_button.visible = self.stock_view
        self.update_clear_stock_action()

    def close_preview(self):
        self.preview_opening.finish()
        self.key_repeat.stop()
        self.set_preview_visibility(False)
        self.preview_button.content = SHOW_PDF_PREVIEW
        self.preview_hint.visible = False
        self.clear_preview()
        self.set_active_row(None)

    async def toggle_preview(self, event=None):
        if self.preview_opening.button is not None or self.normal.busy():
            return
        if self.preview_panel.visible:
            self.close_preview()
            self.resize_rows()
            self.page.update()
            self.page.run_task(self.focus_navigation)
            return
        request = self.preview_opening.start(self.preview_button)
        try:
            if not await self.preview_opening.ready(request):
                return
            if self.normal.busy() or not self.view.visible:
                self.preview_opening.finish()
                self.page.update()
                return
            self.preview_opening.finish()
            self.set_preview_visibility(True)
            self.preview_button.content = HIDE_PDF_PREVIEW
            self.preview_hint.visible = True
            self.resize_rows()
        except asyncio.CancelledError:
            if self.preview_opening.finish(request):
                self.page.update()
            raise
        except Exception as exc:
            self.close_preview()
            self.message(f'プレビューを開けません：{exc}')
            return
        self.page.update()
        self.page.run_task(self.open_preview, self.preview_generation)

    async def open_preview(self, generation):
        if generation != self.preview_generation or not self.preview_panel.visible or not self.view.visible:
            return
        await self.focus_navigation()
        if generation != self.preview_generation or not self.preview_panel.visible or not self.view.visible:
            return
        if self.preview_group is None and self.groups():
            groups = self.groups()
            first = self.first_visible_index(groups)
            after = next((group for group in groups[first:] if group['pdfs']), None)
            target = after or next((group for group in reversed(groups[:first]) if group['pdfs']), groups[first])
            if target is groups[first]:
                await self.show_candidates(target)
            else:
                await self.activate_row(target['key'], scroll=True)
        elif self.candidate_index is not None and not self.image.visible:
            await self.preview(self.preview_group['pdfs'][self.candidate_index])

    async def show_candidates(self, group):
        if self.normal.busy():
            return
        was_open = self.preview_panel.visible
        self.clear_preview()
        self.preview_group = group
        self.set_active_row(group['key'])
        self.set_preview_visibility(True)
        self.preview_button.content = HIDE_PDF_PREVIEW
        self.preview_hint.visible = True
        self.preview_label.value = group['identifier'] + ' / ' + group['material'] + ' / ' + group['pdf_status']
        paths = group['pdfs']
        self.candidates.visible = bool(paths)
        self.preview_label.visible = not paths
        if not was_open:
            self.resize_rows()
        self.set_candidate_navigation(False)
        if paths:
            await self.select_candidate(0)
        else:
            self.page.update()

    def set_candidate_navigation(self, active):
        self.navigating_candidates = active
        multiple = self.preview_group and len(self.preview_group['pdfs']) > 1
        movement = ('←→ PDF候補 ｜ （1）で← 部品へ' if active else
                    '↑↓／クリック 部品 ｜ → PDF候補へ' if multiple else '↑↓／クリック 部品')
        self.preview_hint.value = movement + ' ｜ Enter チェックを切り替え ｜ Esc 閉じる'
        self.highlight_candidate()

    async def open_candidate(self, index):
        if not self.can_navigate() or self.preview_group is None:
            return
        if self.preview_group['key'] != self.active_key:
            return
        path = self.preview_group['pdfs'][index]
        self.opening_candidate = True
        self.key_repeat.stop()
        try:
            await self.normal.open_pdf(path, False)
        finally:
            self.opening_candidate = False

    def candidate_card(self, group, index):
        path = group['pdfs'][index]

        async def show(event):
            if self.preview_group is group and self.can_navigate():
                self.set_candidate_navigation(len(group['pdfs']) > 1)
                await self.select_candidate(index)
                await self.focus_navigation()

        async def launch(event):
            if self.preview_group is group:
                await self.open_candidate(index)
                await self.focus_navigation()

        number = f'（{index + 1}）'
        name = ft.Text(f'{number} {Path(path).name}', max_lines=1, no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS)
        controls = [ft.TextButton(name, tooltip=path, on_click=show, expand=True)]
        if index == self.candidate_index:
            controls.append(ft.IconButton(ft.Icons.OPEN_IN_NEW, tooltip='PDFを開く', on_click=launch, width=36))
        alignment = ft.Alignment.CENTER_RIGHT if index < self.candidate_index else ft.Alignment.CENTER_LEFT
        return ft.Container(ft.Row(controls, spacing=0), alignment=alignment,
            data=index, top=0, height=PDF_CANDIDATE_HEIGHT, border_radius=4,
            border=ft.Border.all(1, ft.Colors.OUTLINE_VARIANT))

    def layout_candidates(self):
        if self.candidate_index is None:
            return
        width = max(0, (self.preview_panel.width or 420) - 16)
        multiple = len(self.preview_group['pdfs']) > 1
        card_width = width * .62 if multiple else width
        center = (width - card_width) / 2
        for card in self.candidates.controls:
            card.width = card_width
            card.left = center + (card.data - self.candidate_index) * (card_width + 8)
            card.content.width = card_width if card.data == self.candidate_index else max(0, center - 8)

    def highlight_candidate(self):
        color = ft.Colors.PRIMARY_CONTAINER if self.navigating_candidates else ft.Colors.SECONDARY_CONTAINER
        for card in self.candidates.controls:
            card.bgcolor = color if card.data == self.candidate_index else None

    async def select_candidate(self, index):
        group = self.preview_group
        if index == self.candidate_index:
            self.page.update()
            return
        self.candidate_index = index
        # Only immediate neighbours are needed to show which ways the user can move.
        visible_indices = range(max(0, index - 1), min(len(group['pdfs']), index + 2))
        self.candidates.controls = [self.candidate_card(group, candidate) for candidate in visible_indices]
        self.layout_candidates()
        self.highlight_candidate()
        await self.preview(group['pdfs'][index])

    async def preview(self, path):
        self.preview_generation += 1
        generation = self.preview_generation
        self.image.visible = False
        self.preview_label.value = f'読込中：{Path(path).name}'
        self.preview_label.visible = True
        self.page.update()
        try:
            async with self.preview_lock:
                if generation != self.preview_generation:
                    return
                source = await asyncio.to_thread(self.normal.make_preview, path)
            if generation == self.preview_generation and self.preview_panel.visible and self.view.visible:
                self.image.src = source
                self.image.visible = True
                self.preview_label.visible = False
        except Exception as exc:
            if generation == self.preview_generation:
                self.preview_label.value = f'プレビューできません：{exc}'
                self.preview_label.visible = True
        if generation == self.preview_generation and self.preview_panel.visible and self.view.visible:
            self.page.update(self.preview_panel)

    async def open_occurrence(self, occurrence):
        if self.normal.busy():
            return
        self.normal.set_busy(True, '元Excelを開いています…')
        self.page.update()
        try:
            shortcut = await asyncio.to_thread(create_sheet_shortcut, occurrence['path'], occurrence['sheet'], self.launch_directory.name)
            await self.launcher.launch_url(shortcut.as_uri(), mode=ft.LaunchMode.EXTERNAL_APPLICATION)
            self.message('元Excelの指定シートを開く要求を送りました')
        except Exception as exc:
            self.message(f'元Excelを開けません：{exc}')
        finally:
            self.normal.set_busy(False)
            self.page.update()

    async def export(self, event=None):
        if self.normal.busy():
            return
        if not any(i['selected'] for i in self.items):
            self.message('出力する部品を選択してください')
            return
        folder = (self.normal.output_folder() or '').strip()
        if not folder or not Path(folder).is_dir():
            self.message('出力先フォルダを指定してください（上段のPDF出力先フォルダを共用します）')
            return
        self.normal.set_busy(True, '部品一覧Excelを作成しています…')
        self.page.update()
        try:
            target = Path(folder) / ('部品一覧_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.xlsx')
            await asyncio.to_thread(export_parts, deepcopy(self.items), target)
            self.message(f'部品一覧Excelを出力しました：{target}')
        except Exception as exc:
            self.message(f'部品一覧Excelを出力できません：{exc}')
        finally:
            self.normal.set_busy(False)
            self.page.update()
