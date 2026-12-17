"""Reusable result rows and list-local keyboard navigation for composite search."""
import asyncio
from collections import OrderedDict
from datetime import datetime
from functools import partial
from pathlib import Path
import inspect
from time import perf_counter
import flet as ft
from assy_expansion_log import SLOW_EXPANSION_SECONDS, record_slow_expansion
from part_rules import space_after_thickness
from app_theme import assy_year_colors
from composite_catalog import display_bom_folder
from preview_keys import VERTICAL_KEYS, VerticalKeyRepeat
from preview_layout import BUTTON_GAP, HINT_HEIGHT, TOOLBAR_SPACING, PreviewDivider

PDF_TITLE_WIDTH = 30
ASSY_NAME_WIDTH = 110
ASSY_LABEL_WIDTH = 52
ASSY_LABEL_GAP = 4
ASSY_LINE_HEIGHT = 34
MAKER_PREFIX = {'いすゞ': 'I', 'ＵＤ': 'U', '日野': 'H', '三菱ふそう': 'F'}


class CompositeRows:
    def init_rows(self):
        self.row_cache = {}
        self.active_key = None
        self.expanded_keys = set()
        self.scroll_offset = 0
        self.viewport_height = 400
        self.assy_columns = 3
        self.assy_name_width = ASSY_NAME_WIDTH
        self.list.on_scroll = self.on_list_scroll
        self.heading_assy = ft.Container(ft.Text('使用ASSY', weight=ft.FontWeight.BOLD), width=440)
        selection_heading = self.normal.header('選択', 0)
        self.selection_badge = selection_heading.controls[1]
        pdf_heading = ft.Row([ft.Text('PDF', width=PDF_TITLE_WIDTH), self.preview_button], spacing=BUTTON_GAP)
        self.heading = ft.Row([self.core_columns([
            ft.Text('項番'), ft.Text('品番／PG'), ft.Text('代表品名'), ft.Text('材料'), pdf_heading,
            selection_heading], header=True),
            self.heading_assy], spacing=8)
        self.heading_box = ft.Container(self.heading, padding=6, height=46,
            bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST)
        self.preview_hint_offset = ft.Container()
        self.preview_hint_strip = ft.Container(ft.Row([self.preview_hint_offset, self.preview_hint], spacing=0),
            height=HINT_HEIGHT)
        self.list_panel = ft.Column([self.preview_hint_strip, self.heading_box, self.list], expand=True, spacing=0,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        # Consume Flutter's default directional focus/scroll action locally.
        # Preview locks the search and result controls. Arrows remain usable
        # even if a PDF candidate button or the close button owns focus.
        self.navigation_focused = False
        self.key_repeat = VerticalKeyRepeat(self.page, self.can_navigate, self.navigate_key)
        self.key_target = ft.TextField(value='', read_only=True, ignore_up_down_keys=True,
            enable_interactive_selection=False, width=1, height=1, opacity=0,
            border=ft.InputBorder.NONE, content_padding=0,
            on_focus=lambda e:setattr(self, 'navigation_focused', True),
            on_blur=lambda e:setattr(self, 'navigation_focused', False))
        previous_keyboard_handler = self.page.on_keyboard_event
        async def route_key(event):
            if self.search_match_dialog is not None:
                if event.key == 'Escape':
                    self.close_search_match_dialog()
                return
            if event.key == 'Escape' and self.preview_opening.button is not None:
                self.close_preview()
                self.page.update()
                return
            if self.can_navigate():
                key = event.key.replace(' ', '')
                if key == 'Escape':
                    await self.toggle_preview()
                    return
                if not self.navigation_focused:
                    if key not in ('ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'):
                        return
                    await self.focus_navigation()
                if key in VERTICAL_KEYS:
                    self.key_repeat.start(event)
                else:
                    self.key_repeat.stop()
                await self.navigate_key(event)
            elif previous_keyboard_handler:
                result = previous_keyboard_handler(event)
                if inspect.isawaitable(result):
                    await result
        self.page.on_keyboard_event = route_key
        self.toolbar_actions.controls.insert(0, self.key_target)
        self.list_host = ft.Container(self.list_panel, expand=True)
        self.preview_divider = PreviewDivider(self.page, self.preview_panel, self.resize_rows, self.focus_navigation, width=8)
        self.body = ft.Row([self.list_host, self.preview_divider.control, self.preview_panel], expand=True, spacing=0,
            vertical_alignment=ft.CrossAxisAlignment.STRETCH)
        self.tab_bar = ft.TabBar(tabs=[self.result_tab, self.stock_tab,
            self.sheet_stock.results_tab, self.sheet_stock.stock_tab])
        self.tabs = ft.Tabs(length=4, selected_index=0, on_change=self.on_tab_change, expand=True,
            content=ft.Column([self.tab_bar, self.toolbar, self.body, self.sheet_stock.view],
                expand=True, spacing=TOOLBAR_SPACING, horizontal_alignment=ft.CrossAxisAlignment.STRETCH))
        self.view = ft.Container(self.tabs, expand=True, visible=False,
            alignment=ft.Alignment.TOP_LEFT)

    @staticmethod
    def core_columns(controls, *, header=False):
        widths = [44, 106, None, 104, None, 96]
        return ft.Row([ft.Container(c, width=w) for c,w in zip(controls,widths)],
            expand=True, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER if header else ft.CrossAxisAlignment.START)

    def on_list_scroll(self, event):
        self.scroll_offset = event.pixels
        self.viewport_height = event.viewport_dimension

    def groups(self):
        return self.items if self.stock_view else self.results

    def sync_selection(self):
        selected = sum(i['selected'] for i in self.items) if self.stock_view else len(self.selection)
        self.selection_badge.content.value = str(selected)
        for group in self.groups():
            cached = self.row_cache.get(group['key'])
            if cached:
                cached['check'].value = group['selected'] if self.stock_view else group['key'] in self.selection

    def render(self):
        groups = self.groups()
        self.result_tab.label.controls[1].content.value = str(len(self.results))
        self.stock_tab.label.controls[1].content.value = str(len(self.items))
        self.update_list_actions()
        stacked = {g['key'] for g in self.items}
        updated = {}
        for number, group in enumerate(groups, 1):
            key = group['key']
            # Selection-only changes retain the actual row controls and scroll state.
            snapshot = {k:v for k,v in group.items() if k != 'selected'}
            signature = (snapshot, self.stock_view, key in stacked, self.page.theme_mode)
            cached = self.row_cache.get(key)
            if (cached is None or cached['signature'] != signature
                    or cached['expanded'] != (key in self.expanded_keys)):
                cached = self.make_row(group, key in stacked, number)
                cached['signature'] = signature
            elif cached['number'].value != str(number):
                cached['number'].value = str(number)
            updated[key] = cached
        self.row_cache = updated
        if self.active_key not in updated:
            self.active_key = None
        rows = [updated[g['key']]['row'] for g in groups]
        if [id(c) for c in self.list.controls] != [id(c) for c in rows]:
            self.list.controls = rows
        self.sync_selection()
        self.resize_rows()

    def make_row(self, group, stacked, number):
        key = group['key']

        async def activate(event):
            if self.can_navigate():
                self.key_repeat.stop()
                await self.activate_row(key)

        async def check(event):
            await self.set_row_checked(key, bool(event.control.value))
        checkbox = ft.Checkbox(on_change=check)
        actions = [checkbox]
        if not self.stock_view and stacked:
            actions.append(ft.Text('ストック済', size=12, color=ft.Colors.PRIMARY,
                tooltip='登録済みです。選択して追加すると、この検索で見つかった使用ASSY・PDF候補を追記できます。'))
        if self.stock_view:
            async def up(e):
                await self.move(key, -1)
            async def down(e):
                await self.move(key, 1)
            actions.append(ft.Row([ft.IconButton(ft.Icons.ARROW_UPWARD, icon_size=16, width=28, height=28, tooltip='上へ', on_click=up),
                ft.IconButton(ft.Icons.ARROW_DOWNWARD, icon_size=16, width=28, height=28, tooltip='下へ', on_click=down)], spacing=0))
        def text(value, lines=2):
            return ft.Text(value, size=14, max_lines=lines, overflow=ft.TextOverflow.ELLIPSIS, tooltip=value)
        identity = ft.Container(text(group['identifier'] or '番号なし'), padding=ft.Padding.symmetric(vertical=6))
        expanded = key in self.expanded_keys
        pdf_controls, base_height = self.pdf_cell(group, expanded)
        pdf = ft.Column(pdf_controls, spacing=0)
        assy, assy_height = self.assy_cell(group, expanded)
        number_label = text(str(number), lines=1)
        number_cell = ft.Container(number_label, padding=ft.Padding.symmetric(vertical=6))
        if not self.stock_view:
            number_label.color = ft.Colors.PRIMARY
            number_label.tooltip = None
            number_cell.tooltip = '検索一致情報'
            number_cell.on_click = lambda event: self.show_search_match_dialog(key)
        core = self.core_columns([ft.Row([number_cell]),
            identity, ft.Container(text(' '.join(group['name'].splitlines())), padding=ft.Padding.symmetric(vertical=6)),
            ft.Container(text(space_after_thickness(group['material']) or '未記載'), padding=ft.Padding.symmetric(vertical=6)),
            ft.Container(pdf, padding=ft.Padding.only(top=6)),
            ft.Column(actions, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.CENTER)])
        padded_core = ft.Container(core, expand=True, padding=ft.Padding.only(top=6))
        row = ft.Container(ft.Row([padded_core, assy], spacing=8, vertical_alignment=ft.CrossAxisAlignment.START),
            # Rebuilt keyed controls are reconciled as frozen by Flet 1.0.1.
            # Rows use object identity; scrolling already uses pixel offsets.
            padding=ft.Padding(left=6, top=0, right=6, bottom=6),
            on_click=activate if self.preview_panel.visible else None,
            bgcolor=ft.Colors.SECONDARY_CONTAINER if key == self.active_key else None,
            border=ft.Border(bottom=ft.BorderSide(1, ft.Colors.OUTLINE_VARIANT)))
        return dict(row=row, core=core, number=number_label, check=checkbox, assy=assy, activate=activate,
            group=group, expanded=expanded, pdf=pdf, base_height=base_height, assy_height=assy_height+7)

    def pdf_cell(self, group, expanded):
        pdfs = group['pdfs']
        key = group['key']
        pdf_controls = []
        for path in (pdfs if expanded else pdfs[:2]):
            async def folder(e, path=path):
                if not self.normal.busy():
                    await self.normal.open_pdf(path, True)
            async def launch(e, path=path):
                if not self.normal.busy():
                    await self.normal.open_pdf(path, False)
            pdf_controls.append(ft.Column([
                ft.Container(ft.Text(str(Path(path).parent), size=12, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    on_click=folder, tooltip=str(Path(path).parent), ink=True),
                ft.Container(ft.Text(Path(path).name, size=14, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, color=ft.Colors.PRIMARY),
                    on_click=launch, tooltip=path, ink=True),
            ], spacing=0, height=40))
        if not pdfs:
            status = group['pdf_status']
            pdf_controls.append(ft.Text(status, size=14, max_lines=2,
                                        overflow=ft.TextOverflow.ELLIPSIS, tooltip=status))
        if len(pdfs)>2:
            pdf_controls.append(ft.TextButton('折りたたむ' if expanded else f'他{len(pdfs)-2}件を表示',
                on_click=partial(self.request_expansion, key), height=28))
        shown = len(pdfs) if expanded else min(2, len(pdfs))
        pdf_height = max(40, shown * 40) + (28 if len(pdfs) > 2 else 0)
        return pdf_controls, max(72, pdf_height + 18)

    def assy_cell(self, group, expanded):
        sheets = OrderedDict()
        seen = set()
        for occurrence in group['occurrences']:
            source = (occurrence['path'], occurrence['sheet'])
            if source in seen:
                continue
            seen.add(source)
            original = occurrence['sheet']
            maker, _ = self.vehicle_specs.get(occurrence['product_id'], (None, None))
            folder = occurrence.get('folder')
            if not isinstance(folder, str):
                path = Path(occurrence['path'])
                folder = str(path.parent.relative_to(self.bom_root)) if self.bom_root and path.is_relative_to(self.bom_root) else ''
            body_type = folder.replace('\\', '/').split('/', 1)[0]
            section = self.assy_aliases.get(original, original), display_bom_folder(body_type) if body_type != '.' else ''
            sheets.setdefault(section, []).append((occurrence, MAKER_PREFIX.get(maker, '')))
        entries = list(sheets.items())
        controls, height = [], 0
        columns = self.assy_columns
        hidden = len(entries)>2 or any(len(v)>columns for _,v in entries)
        for (sheet, body_type), occurrences in (entries if expanded else entries[:2]):
            heading = f'{sheet}（{body_type}）' if body_type else sheet
            labels = []
            occurrences = sorted(occurrences, key=lambda item: (not item[0]['product_id'], item[0]['product_id']))
            for occurrence, prefix in (occurrences if expanded else occurrences[:columns]):
                async def launch(event, occurrence=occurrence):
                    await self.open_occurrence(occurrence)
                vehicle_id = occurrence['product_id']
                label = prefix + vehicle_id if vehicle_id else Path(occurrence['path']).name
                background, foreground = assy_year_colors(vehicle_id, self.page.theme_mode)
                labels.append(ft.Container(ft.Text(label, size=13, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                    color=foreground),
                    width=ASSY_LABEL_WIDTH, height=26, padding=ft.Padding.symmetric(horizontal=4),
                    alignment=ft.Alignment.CENTER_LEFT,
                    bgcolor=background,
                    border_radius=4, ink=True, on_click=launch,
                    tooltip=self.occurrence_tooltip(occurrence, sheet)))
            lines = [ft.Row(labels[i:i+columns], spacing=ASSY_LABEL_GAP, height=ASSY_LINE_HEIGHT,
                vertical_alignment=ft.CrossAxisAlignment.CENTER) for i in range(0,len(labels),columns)]
            line_height = len(lines) * ASSY_LINE_HEIGHT + 1
            controls.append(ft.Container(ft.Row([ft.Text(heading, size=13, width=self.assy_name_width, max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS, tooltip=heading), ft.Column(lines, spacing=0)], spacing=6,
                vertical_alignment=ft.CrossAxisAlignment.CENTER), height=line_height,
                border=ft.Border(bottom=ft.BorderSide(1,ft.Colors.OUTLINE_VARIANT))))
            height += line_height
        if hidden:
            controls.append(ft.TextButton('折りたたむ' if expanded else f'… 使用ASSYをすべて表示（{len(seen)}件）',
                height=28, on_click=partial(self.request_expansion, group['key'])))
            height += 28
        return ft.Container(ft.Column(controls, spacing=0)), height

    @staticmethod
    def occurrence_tooltip(occurrence, display_sheet=None):
        stamp = occurrence.get('mtime')
        try:
            updated = datetime.fromtimestamp(stamp / 1_000_000_000).strftime('%Y-%m-%d %H:%M:%S') if stamp is not None else '未記録'
        except (TypeError, ValueError, OSError, OverflowError):
            updated = '未記録'
        excel_path = Path(occurrence['path'])
        tooltip = f"構成部品表パス：{excel_path.parent.name}\nファイル名：{excel_path.name}\n更新日時：{updated}"
        if display_sheet is not None and display_sheet != occurrence['sheet']:
            tooltip += f"\n元シート名：{occurrence['sheet']}"
        return tooltip

    async def request_expansion(self, key, event):
        cached = self.row_cache.get(key)
        if (cached is None or cached.get('expanding') or self.normal.busy()
                or not self.view.visible or self.active_tab >= 2):
            return
        button = event.control
        started = perf_counter()
        work_started = None
        label, disabled = button.content, button.disabled
        expanded = key not in self.expanded_keys
        tab, preview = self.active_tab, self.preview_panel.visible
        parts = len(self.groups())
        group = cached['group']
        outcome = 'cancelled'
        cached['expanding'] = True
        try:
            button.content = '展開中…' if expanded else '折りたたみ中…'
            button.disabled = True
            button.update()
            # Let the Flet transport send the status patch before building controls.
            await asyncio.sleep(0)
            if (self.row_cache.get(key) is cached and self.view.visible and self.active_tab == tab
                    and self.preview_panel.visible == preview and not self.normal.busy()):
                work_started = perf_counter()
                self.expand_row(key)
                outcome = 'completed'
        except Exception:
            outcome = 'failed'
            raise
        finally:
            cached.pop('expanding', None)
            button.content = label
            button.disabled = disabled
            if outcome != 'completed' and self.row_cache.get(key) is cached:
                if any(control is button for control in
                       (*cached['pdf'].controls, *cached['assy'].content.controls)):
                    try:
                        button.update()
                    except Exception:
                        # Preserve the original failure during a client disconnect.
                        pass
            finished = perf_counter()
            if work_started is None:
                work_started = finished
            if finished - started >= SLOW_EXPANSION_SECONDS:
                await asyncio.to_thread(
                    record_slow_expansion, expanded=expanded, stock_view=tab == 1,
                    preview=preview, parts=parts, occurrences=len(group['occurrences']),
                    pdfs=len(group['pdfs']), wait_seconds=work_started - started,
                    work_seconds=finished - work_started, total_seconds=finished - started,
                    outcome=outcome,
                )

    def expand_row(self, key):
        if self.normal.busy():
            return
        cached = self.row_cache.get(key)
        if cached is None:
            return
        expanded = key not in self.expanded_keys
        group = cached['group']
        assy, assy_height = self.assy_cell(group, expanded)
        # PDF candidates and ASSY share the expansion state for the row.
        if len(group['pdfs']) > 2:
            pdf_controls, cached['base_height'] = self.pdf_cell(group, expanded)
            cached['pdf'].controls = pdf_controls
        if expanded:
            self.expanded_keys.add(key)
        else:
            self.expanded_keys.remove(key)
        cached['expanded'] = expanded
        cached['assy'].content = assy.content
        cached['assy_height'] = assy_height + 7
        cached['row'].height = max(cached['base_height'], cached['assy_height'])
        cached['row'].update()
        self.page.run_task(self.focus_navigation)

    async def focus_navigation(self):
        if self.view.visible and self.active_tab < 2 and not self.normal.busy():
            await self.key_target.focus()

    def first_visible_index(self, groups):
        offset = 0
        for index, group in enumerate(groups):
            row = self.row_cache[group['key']]['row']
            if offset + row.height > self.scroll_offset:
                return index
            offset += row.height
        return len(groups) - 1

    def resize_rows(self):
        width = self.page.width or 1400
        previous_right = min(660, max(370, width * 0.35))
        # Fixed columns, including the row number, plus gaps and page/row padding.
        fixed_width = 430
        flexible = max(0, width - previous_right - fixed_width)
        name_width = max(81, flexible * 3 / 7 * 0.54)
        material_width = 125
        material_to_pdf = 208 - material_width
        pdf_width = max(224, flexible * 4 / 7 * 0.75) + material_to_pdf
        right_width = max(0, width - fixed_width - (material_width - 104) - name_width - pdf_width)
        compact = self.preview_panel.visible
        panel_width = right_width
        if compact:
            # Keep the PDF heading and close button visible as the other columns contract.
            spare_material = material_width - 64
            spare_name = name_width - 56
            spare_pdf = pdf_width - 224
            panel_width = self.preview_divider.fit(right_width, right_width + spare_material + spare_name + spare_pdf)
            extra = max(0, panel_width - right_width)
            material_width -= min(extra, spare_material)
            name_width -= min(max(0, extra - spare_material), spare_name)
            pdf_width -= min(max(0, extra - spare_material - spare_name), spare_pdf)
            reclaimed = max(0, right_width - panel_width)
            name_width += reclaimed * 0.4
            pdf_width += reclaimed * 0.6
        heading_width = PDF_TITLE_WIDTH + BUTTON_GAP + self.preview_button.width
        # Preserve the space transferred from material after the name column's adjustment.
        reduced_pdf_width = min(pdf_width,
            max(heading_width, (pdf_width - material_to_pdf) * 0.8) + material_to_pdf)
        name_width += pdf_width - reduced_pdf_width
        pdf_width = reduced_pdf_width
        self.heading.controls[0].controls[2].width = name_width
        self.heading.controls[0].controls[3].width = material_width
        self.heading.controls[0].controls[4].width = pdf_width
        core_heading = self.heading.controls[0]
        self.preview_hint_offset.width = (
            sum(cell.width for cell in core_heading.controls[:4]) + 4 * core_heading.spacing
            + self.heading_box.padding + PDF_TITLE_WIDTH + BUTTON_GAP)
        self.preview_panel.width = panel_width
        self.image.width = max(0, panel_width - 16)
        self.layout_candidates()
        self.heading_assy.visible = not compact
        # Row padding consumes 12px; the external preview does not.
        self.heading_assy.width = max(0, right_width - 12)
        assy_name_width = min(190, max(ASSY_NAME_WIDTH, int(self.heading_assy.width * .43)))
        columns = max(1, int((self.heading_assy.width - assy_name_width - 6 + ASSY_LABEL_GAP)
                             // (ASSY_LABEL_WIDTH + ASSY_LABEL_GAP)))
        reflow_assy = self.assy_columns != columns or self.assy_name_width != assy_name_width
        self.assy_columns = columns
        self.assy_name_width = assy_name_width
        for group in self.groups():
            cached = self.row_cache.get(group['key'])
            if cached is None:
                continue
            cached['core'].controls[2].width = name_width
            cached['core'].controls[3].width = material_width
            cached['core'].controls[4].width = pdf_width
            if reflow_assy:
                assy, height = self.assy_cell(group, group['key'] in self.expanded_keys)
                cached['assy'].content = assy.content
                cached['assy_height'] = height + 7
            cached['assy'].visible = not compact
            cached['assy'].width = self.heading_assy.width
            # Keep the same heights on toggle so scroll position remains stable.
            cached['row'].height = max(cached['base_height'],cached['assy_height'])

    def set_active_row(self, key):
        if key == self.active_key:
            return
        previous = self.row_cache.get(self.active_key)
        if previous is not None:
            previous['row'].bgcolor = None
        self.active_key = key
        current = self.row_cache.get(key)
        if current is not None:
            current['row'].bgcolor = ft.Colors.SECONDARY_CONTAINER

    async def activate_row(self, key, scroll=False):
        if self.normal.busy() or not self.preview_panel.visible:
            return
        self.set_active_row(key)
        # Arrow events already originate in this listener. Refocusing on every
        # repeat adds an unnecessary native round trip to keyboard navigation.
        if not scroll:
            await self.focus_navigation()
        if self.active_key != key or not self.view.visible or not self.preview_panel.visible or self.normal.busy():
            return
        if scroll:
            offset = 0
            for group in self.groups():
                row = self.row_cache[group['key']]['row']
                if group['key']==key:
                    if offset<self.scroll_offset or offset+row.height>self.scroll_offset+self.viewport_height:
                        await self.list.scroll_to(offset=max(0,offset if offset<self.scroll_offset else offset+row.height-self.viewport_height))
                    break
                offset += row.height
        if self.preview_panel.visible and self.active_key == key:
            group = next((g for g in self.groups() if g['key']==key),None)
            if group:
                await self.show_candidates(group)

    async def navigate_key(self, event):
        if not self.can_navigate():
            return
        arrow = event.key.replace(' ', '')
        if arrow in ('Enter', 'NumpadEnter'):
            cached = self.row_cache.get(self.active_key)
            if cached:
                await self.set_row_checked(self.active_key, not cached['check'].value)
            return
        direction = {'ArrowDown': 1, 'ArrowUp': -1}.get(arrow)
        if self.navigating_candidates:
            if arrow == 'ArrowLeft' and self.candidate_index == 0:
                self.set_candidate_navigation(False)
                self.page.update()
            else:
                step = {'ArrowRight': 1, 'ArrowLeft': -1}.get(arrow, direction)
                if step is not None:
                    last = len(self.preview_group['pdfs']) - 1
                    index = max(0, min(last, self.candidate_index + step))
                    if index != self.candidate_index:
                        await self.select_candidate(index)
            return
        if arrow == 'ArrowRight':
            group = self.preview_group
            if group and group['key'] == self.active_key and len(group['pdfs']) > 1:
                self.set_candidate_navigation(True)
                self.page.update()
            return
        if direction is None:
            return
        groups = self.groups()
        index = next((i for i, group in enumerate(groups) if group['key'] == self.active_key),
                     -1 if direction > 0 else len(groups))
        end = len(groups) if direction > 0 else -1
        for target in range(index + direction, end, direction):
            if groups[target]['pdfs']:
                await self.activate_row(groups[target]['key'], scroll=True)
                return

    def can_navigate(self):
        return (self.view.visible and self.preview_panel.visible and not self.opening_candidate
                and self.search_match_dialog is None and not self.normal.busy())
