"""Keyboard and list state for the PDF filename mode's preview pane."""
import asyncio
from datetime import datetime
import inspect
from pathlib import Path

import flet as ft
from normal_search import path_key
from preview_keys import VERTICAL_KEYS, VerticalKeyRepeat
from preview_layout import BUTTON_GAP, HINT_HEIGHT, RESULT_ROW_HEIGHT as ROW_HEIGHT, PreviewOpening


HEADING_HEIGHT = 48
HEADING_PADDING = 6
FILE_NAME_TITLE_WIDTH = 60
COLUMN_GAP = 8
ROW_NUMBER_WIDTH = 40
SHOW_PREVIEW = 'PDFプレビューを表示'
HIDE_PREVIEW = 'PDFプレビューを閉じる'


class NormalPreview:
    def init_preview(self):
        self.auto_preview = True
        self.preview_index = None
        self.preview_stock = False
        self.preview_rows = []
        self.preview_checks = {}
        self.preview_paths = []
        self.preview_path_cells = []
        self.preview_name_cells = []
        self.preview_offset = 0
        self.preview_viewport = None
        self.preview_focused = False
        self.preview_opening = PreviewOpening(self.page)
        self.key_repeat = VerticalKeyRepeat(self.page, self.preview_has_focus, self.move_preview)
        self.preview_target = ft.TextField(width=1, height=1, read_only=True,
            ignore_up_down_keys=True, opacity=0, visible=False, border=ft.InputBorder.NONE,
            enable_interactive_selection=False, content_padding=0,
            on_focus=self.on_preview_focus,
            on_blur=self.blur_preview)
        button_style = ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=8), text_style=ft.TextStyle(size=13))
        self.preview_button = ft.OutlinedButton(SHOW_PREVIEW, on_click=self.toggle_preview,
            width=144, height=34, style=button_style)
        self.stack_preview_button = ft.OutlinedButton(SHOW_PREVIEW, on_click=self.toggle_preview,
            width=144, height=34, style=button_style)
        self.preview_close_button = ft.OutlinedButton(HIDE_PREVIEW, on_click=self.toggle_preview,
            width=144, height=34, style=button_style)
        self.preview_hint = ft.Text('↑↓ PDFを移動 ｜ Enter チェックを切り替え ｜ Esc 閉じる', size=12, visible=False)
        self.preview_list = ft.ListView(expand=True, spacing=0, padding=0, item_extent=ROW_HEIGHT,
            build_controls_on_demand=True, on_scroll=self.track_preview_scroll)
        self.preview_heading = ft.Row(spacing=COLUMN_GAP)
        self.preview_hint_offset = ft.Container()
        self.preview_hint_strip = ft.Container(ft.Row([self.preview_hint_offset, self.preview_hint], spacing=0),
            height=HINT_HEIGHT)
        self.preview_listing = ft.Column([ft.Stack([self.preview_hint_strip, self.preview_target]),
            ft.Container(self.preview_heading, height=HEADING_HEIGHT,
            padding=ft.Padding.symmetric(horizontal=HEADING_PADDING), bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST),
            self.preview_list], spacing=0, visible=False)
        previous = self.page.on_keyboard_event

        async def route(event):
            if event.key == 'Escape' and self.view.visible and self.folder_filter.is_open:
                self.dismiss_folder_filter()
                return
            if event.key == 'Escape' and self.preview_opening.button is not None:
                self.close_preview(manual=True)
                self.page.update()
                return
            if not self.can_navigate():
                if previous:
                    result = previous(event)
                    if inspect.isawaitable(result):
                        await result
                return
            key = event.key.replace(' ', '')
            if key == 'Escape' and self.preview_has_focus():
                await self.toggle_preview()
            elif key in VERTICAL_KEYS and self.preview_has_focus():
                self.key_repeat.start(event)
                await self.move_preview(event)
            elif key in ('Enter', 'NumpadEnter') and self.preview_has_focus() and self.preview_index is not None:
                self.key_repeat.stop()
                await self.toggle_preview_check(self.preview_index)

        self.page.on_keyboard_event = route

    async def move_preview(self, event):
        delta = -1 if event.key.replace(' ', '') == 'ArrowUp' else 1
        index = 0 if self.preview_index is None else self.preview_index + delta
        await self.preview_at(index, scroll=True)

    def can_navigate(self):
        return (self.view.visible and self.preview_panel.visible
                and not self.busy() and not self.folder_filter.is_open)

    def preview_has_focus(self):
        return self.can_navigate() and self.preview_focused

    async def on_preview_focus(self, event=None):
        self.preview_focused = self.view.visible and self.preview_panel.visible

    async def blur_preview(self, event=None):
        self.preview_focused = False
        self.key_repeat.stop()

    async def focus_preview(self):
        if self.can_navigate():
            await self.preview_target.focus()

    async def retain_preview_focus(self):
        if self.preview_has_focus():
            await self.focus_preview()

    def track_preview_scroll(self, event):
        self.preview_offset, self.preview_viewport = event.pixels, event.viewport_dimension

    def set_preview_layout(self):
        width = self.page.width or 1200
        old_panel = max(350, width * .40)
        # Start with equal columns and shorten the path first when widening the preview.
        fixed_width = 263
        panel_limit = max(350, width - fixed_width - 440)
        default_width = min(old_panel + max(0, width - old_panel - fixed_width) * .10,
                            panel_limit)
        min_path, min_name = 76, 220
        panel_width = self.preview_divider.fit(default_width, width - fixed_width - min_path - min_name)
        self.preview_panel.width = panel_width
        remaining = max(0, width - panel_width - fixed_width)
        name_width = max(remaining / 2, min(min_name, max(0, remaining - min_path)))
        path_width = remaining - name_width
        self.preview_hint_offset.width = (HEADING_PADDING + ROW_NUMBER_WIDTH + 2 * COLUMN_GAP
                                          + path_width + FILE_NAME_TITLE_WIDTH + BUTTON_GAP)
        for cell in self.preview_path_cells:
            cell.width = path_width
        for cell in self.preview_name_cells:
            cell.width = name_width

    def build_preview_rows(self, items):
        self.preview_rows, self.preview_paths = [], []
        current_rows = self.preview_rows
        self.preview_path_cells, self.preview_name_cells, self.preview_checks = [], [], {}

        def columns(number, folder, name, date, check):
            path_cell = ft.Container(folder)
            name_cell = ft.Container(name)
            self.preview_path_cells.append(path_cell)
            self.preview_name_cells.append(name_cell)
            return [ft.Container(number, width=ROW_NUMBER_WIDTH), path_cell, name_cell,
                    ft.Container(date, width=85), ft.Container(check, width=66, alignment=ft.Alignment.CENTER)]

        def link(value, path, select_in_explorer, tooltip, *, color=None, lines=1):
            async def open_link(event):
                if self.can_navigate() and self.preview_rows is current_rows:
                    await self.focus_preview()
                    if self.can_navigate() and self.preview_rows is current_rows:
                        await self.open_pdf(path, select_in_explorer)

            # TextSpan handles hits on the text itself, so the rest of the cell selects the row.
            span = ft.TextSpan(value, on_click=open_link)
            return ft.Text(spans=[span], color=color, max_lines=lines,
                           overflow=ft.TextOverflow.ELLIPSIS, tooltip=tooltip)

        self.preview_heading.controls = columns(
            ft.Text('項番'), ft.Text('パス'),
            ft.Row([ft.Text('ファイル名', size=12, weight=ft.FontWeight.BOLD, width=FILE_NAME_TITLE_WIDTH),
                    self.preview_close_button],
                   spacing=BUTTON_GAP, vertical_alignment=ft.CrossAxisAlignment.CENTER), ft.Text('更新日時'),
            self.selection_heading(self.preview_stock))
        boxes = self.selection_boxes[self.preview_stock]
        stacked = {path_key(item['path']) for item in self.items}
        for index, item in enumerate(items):
            path = item['path']
            self.preview_paths.append(path)
            key = path_key(path)
            original = boxes[key]
            meta = self.metadata.get(key, item)
            stamp = meta.get('modified')
            date = datetime.fromtimestamp(stamp).strftime('%Y/%m/%d\n%H:%M') if stamp is not None else '—'
            status = '（参照不可）' if meta.get('available') is False else ''

            async def select(event, index=index):
                if self.can_navigate() and self.preview_rows is current_rows:
                    await self.preview_at(index)
                    await self.focus_preview()

            async def change(event, key=key):
                if self.can_navigate() and self.preview_rows is current_rows:
                    await self.focus_preview()
                    if self.can_navigate() and self.preview_rows is current_rows:
                        await self.set_row_check(self.preview_stock, key, bool(event.control.value))

            checkbox = ft.Checkbox(value=original.value, disabled=original.disabled,
                                   tooltip=original.tooltip, on_change=change)
            self.preview_checks[key] = checkbox
            check = self.stocked_checkbox(checkbox) if not self.preview_stock and key in stacked else checkbox
            self.preview_rows.append(ft.Container(ft.Row(columns(
                ft.Text(str(index + 1)), link(self.folder_label(path), path, True, str(Path(path).parent)),
                link(Path(path).name + status, path, False, path + status, color=ft.Colors.PRIMARY, lines=2),
                ft.Text(date, size=13), check), spacing=COLUMN_GAP), on_click=select, height=ROW_HEIGHT,
                padding=ft.Padding.symmetric(horizontal=6),
                border=ft.Border(bottom=ft.BorderSide(1, ft.Colors.OUTLINE_VARIANT))))
        self.preview_list.controls = self.preview_rows
        self.set_preview_layout()

    async def toggle_preview(self, event=None):
        if self.preview_opening.button is not None or self.busy() or self.pending_selection:
            return
        if self.preview_panel.visible:
            if event is None or event.control is self.preview_close_button:
                self.close_preview(manual=True)
                self.page.update()
            return
        if event is not None and event.control is self.preview_close_button:
            return
        is_stock = self.tabs.selected_index == 1
        items = self.items if is_stock else self.results
        if not items:
            self.report_error('プレビューするPDFがありません')
            return
        self.close_folder_filter()
        button = self.stack_preview_button if is_stock else self.preview_button
        request = self.preview_opening.start(button)
        try:
            if not await self.preview_opening.ready(request):
                return
            if not self.view.visible or self.busy() or self.pending_selection:
                self.preview_opening.finish()
                self.page.update()
                return
            self.preview_opening.finish()
            self.show_preview(items, is_stock=is_stock)
        except asyncio.CancelledError:
            if self.preview_opening.finish(request):
                self.page.update()
            raise
        except Exception as exc:
            self.preview_opening.finish()
            self.report_error(f'プレビューを開けません：{exc}')
            return
        self.auto_preview = True
        await self.focus_preview()

    def show_preview(self, items, *, is_stock, index=0):
        self.preview_opening.finish()
        self.key_repeat.stop()
        self.preview_stock = is_stock
        self.preview_index = None
        self.build_preview_rows(items)
        self.preview_panel.visible = self.preview_hint.visible = True
        if not self.preview_divider.control.visible:
            self.preview_divider.set_visible(True)
        self.preview_target.visible = True
        self.preview_button.content = HIDE_PREVIEW
        self.stack_preview_button.content = HIDE_PREVIEW
        self.preview_close_button.visible = True
        self.update_tab_actions()
        self.tab_content.visible = False
        self.preview_listing.visible = True
        self.select_preview(index)
        self.page.run_task(self.scroll_preview_to, self.preview_rows, index)

    def refresh_open_preview(self):
        items = self.items if self.preview_stock else self.results
        if not items:
            self.close_preview()
            return
        current_path = self.preview_paths[self.preview_index]
        index = next((i for i, item in enumerate(items) if item['path'] == current_path),
                     min(self.preview_index, len(items) - 1))
        self.show_preview(items, is_stock=self.preview_stock, index=index)

    async def scroll_preview_to(self, rows, index):
        if (self.preview_list.parent is not None and self.can_navigate()
                and rows is self.preview_rows and index == self.preview_index):
            self.preview_offset = index * ROW_HEIGHT
            await self.preview_list.scroll_to(offset=self.preview_offset)

    def close_preview(self, *, manual=False):
        if manual:
            self.auto_preview = False
        self.preview_opening.finish()
        if not self.preview_panel.visible:
            return
        self.key_repeat.stop()
        self.preview_panel.visible = self.preview_hint.visible = False
        self.preview_divider.set_visible(False)
        self.preview_target.visible = self.preview_focused = False
        self.preview_button.content = SHOW_PREVIEW
        self.stack_preview_button.content = SHOW_PREVIEW
        self.preview_close_button.visible = False
        self.update_tab_actions()
        self.tab_content.visible = True
        self.preview_listing.visible = False
        self.preview_index = None
        self.preview_offset, self.preview_viewport = 0, None
        self.preview_rows, self.preview_paths = [], []
        self.preview_path_cells, self.preview_name_cells, self.preview_checks = [], [], {}
        self.preview_list.controls = []
        self.clear_preview()

    async def preview_at(self, index, *, scroll=False):
        if not self.can_navigate() or not self.preview_rows:
            return
        index = max(0, min(len(self.preview_rows) - 1, index))
        if index == self.preview_index:
            return
        self.select_preview(index)
        if scroll:
            top = index * ROW_HEIGHT
            viewport = self.preview_viewport or max(ROW_HEIGHT, (self.page.height or 800) - 300)
            offset = max(0, min(top, max(self.preview_offset, top + ROW_HEIGHT - viewport)))
            if offset != self.preview_offset:
                self.preview_offset = offset
                await self.preview_list.scroll_to(offset=offset)

    def select_preview(self, index):
        if self.preview_index is not None:
            self.preview_rows[self.preview_index].bgcolor = None
        self.preview_index = index
        self.preview_rows[index].bgcolor = ft.Colors.SECONDARY_CONTAINER
        self.request_preview(self.preview_paths[index])

    async def toggle_preview_check(self, index):
        key = path_key(self.preview_paths[index])
        checkbox = self.preview_checks[key]
        if not checkbox.disabled and not self.pending_selection:
            await self.set_row_check(self.preview_stock, key, not checkbox.value)
