"""Preview adopted drawings and select output rows in workbook order."""
import asyncio
import inspect
from pathlib import Path

import flet as ft
import pandas as pd
from part_rules import space_after_thickness
from preview_keys import VERTICAL_KEYS, VerticalKeyRepeat
from preview_layout import BUTTON_GAP, HINT_HEIGHT, RESULT_ROW_HEIGHT as ROW_HEIGHT, PreviewDivider, PreviewOpening


HEADING_HEIGHT = 56
PDF_TITLE_WIDTH = 50
HEADINGS = ('項番', '品名', '材料', '品番/PG名', '抽出対象', '複数候補')
PDF_COLUMN = len(HEADINGS)


def text_value(value):
    return '' if pd.isna(value) else str(value).strip()


def pdf_status_color(status):
    return {'未検出': ft.Colors.RED_700, '複数候補': ft.Colors.ORANGE_800}.get(status, ft.Colors.GREY_600)


@ft.control('Container')
class BomTableArea(ft.Container):
    def is_isolated(self):
        # While the preview covers the table, transmit its visibility without
        # diffing every cell. Changes to the ordinary table are sent on close.
        return not self.visible


@ft.control('Column')
class BomPreviewListing(ft.Column):
    def is_isolated(self):
        # Retain the last transmitted rows while the ordinary table is visible.
        return not self.visible


class BomPreview:
    def __init__(self, page, *, busy, make_preview, split_path, set_output_target, candidate_button, report_error):
        self.page, self.busy = page, busy
        self.report_error = report_error
        self.make_preview, self.split_path = make_preview, split_path
        self.set_output_target = set_output_target
        self.candidate_button = candidate_button
        self.candidate_dialog_open = False
        self.on_visibility = None
        self.index = None
        self.paths = []
        self.generation = 0
        self.pending = None
        self.loading = False
        self.checkboxes = []
        self.source = None
        self.rows = []
        self.fixed_pdf_width = None
        self.selection_changed = False
        self.navigation_focused = False
        self.opening = PreviewOpening(page)
        self.key_repeat = VerticalKeyRepeat(page, self.can_navigate, self.move_preview)
        self.offset = 0
        self.viewport = None
        button_style = ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=8),
                                     text_style=ft.TextStyle(size=13))
        self.button = ft.OutlinedButton('PDFプレビューを表示', width=150, height=34, style=button_style)
        self.close_button = ft.OutlinedButton('PDFプレビューを閉じる', width=150, height=34, style=button_style)
        self.hint = ft.Text('↑↓ 行を移動 ｜ Enter チェックを切り替え ｜ Esc 閉じる', size=12, visible=False)
        self.key_target = ft.TextField(width=1, height=1, read_only=True, opacity=0, visible=False,
            ignore_up_down_keys=True, enable_interactive_selection=False,
            border=ft.InputBorder.NONE, content_padding=0,
            on_focus=lambda e: setattr(self, 'navigation_focused', True),
            on_blur=lambda e: setattr(self, 'navigation_focused', False))
        def heading_text(label, width=None):
            return ft.Text(label, size=12, weight=ft.FontWeight.BOLD, width=width)

        pdf_heading = ft.Row([heading_text('出力PDF', PDF_TITLE_WIDTH), self.close_button],
            spacing=BUTTON_GAP, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        self.heading = ft.Container(
            self.columns([*[heading_text(name) for name in HEADINGS], pdf_heading,
                          heading_text('重複'), heading_text('出力対象')]),
            padding=6, height=HEADING_HEIGHT, bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST)
        # The hint can extend into the space above the preview on narrow screens.
        hint_position = ft.Container(self.hint, left=PDF_TITLE_WIDTH + BUTTON_GAP, width=360,
            height=HINT_HEIGHT, alignment=ft.Alignment.CENTER_LEFT)
        hint = ft.Stack([hint_position], height=HINT_HEIGHT, clip_behavior=ft.ClipBehavior.NONE)
        self.hint_strip = ft.Container(self.columns([*[ft.Container() for _ in HEADINGS], hint, None, None]),
            height=HINT_HEIGHT, padding=ft.Padding.symmetric(horizontal=6))
        self.list = ft.ListView(expand=True, padding=0, spacing=0, item_extent=ROW_HEIGHT,
            build_controls_on_demand=True, on_scroll=self.track_scroll)
        self.listing = BomPreviewListing([self.hint_strip, self.heading, self.list], spacing=0, visible=False)
        self.label = ft.Text(size=14, color=ft.Colors.PRIMARY, weight=ft.FontWeight.BOLD,
            max_lines=2, overflow=ft.TextOverflow.ELLIPSIS)
        self.image = ft.Image(src='', fit=ft.BoxFit.CONTAIN, expand=True, visible=False)
        self.panel = ft.Container(ft.Column([self.label,
            self.image], expand=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            padding=8, margin=ft.Margin.only(top=HINT_HEIGHT),
            bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST, visible=False)
        self.divider = PreviewDivider(page, self.panel, self.resize, self.focus)

    @staticmethod
    def columns(controls):
        widths = ((36, None), (None, 2), (88, None), (73, None), (54, None), (72, None),
                  (None, 5), (60, None), (56, None))
        return ft.Row([ft.Container(control, width=width, expand=expand,
            alignment=ft.Alignment.CENTER if index > PDF_COLUMN else None)
            for index, (control, (width, expand)) in enumerate(zip(controls, widths))], spacing=8)

    def bind_keyboard(self):
        previous = self.page.on_keyboard_event

        async def route(event):
            if self.candidate_dialog_open:
                return
            if event.key == 'Escape' and self.opening.button is not None:
                self.close()
                self.page.update()
                return
            if not self.can_navigate():
                if previous:
                    result = previous(event)
                    if inspect.isawaitable(result):
                        await result
                return
            key = event.key.replace(' ', '')
            if key == 'Escape':
                self.close()
                self.page.update()
            elif key in VERTICAL_KEYS:
                if not self.navigation_focused:
                    await self.focus()
                self.key_repeat.start(event)
                await self.move_preview(event)
            elif key in ('Enter', 'NumpadEnter') and self.navigation_focused:
                await self.toggle_checked()
        self.page.on_keyboard_event = route

    async def move_preview(self, event):
        delta = -1 if event.key.replace(' ', '') == 'ArrowUp' else 1
        index = self.index if self.index is not None else (-1 if delta > 0 else len(self.paths))
        end = len(self.paths) if delta > 0 else -1
        for target in range(index + delta, end, delta):
            if self.paths[target]:
                await self.select(target, scroll=True)
                return

    def can_navigate(self):
        return self.panel.visible and not self.busy() and not self.candidate_dialog_open

    async def focus(self):
        if self.can_navigate():
            await self.key_target.focus()

    def resize(self):
        width = self.page.width or 1200
        heading_columns = self.heading.content
        fixed_width = sum(cell.width or 0 for i, cell in enumerate(heading_columns.controls) if i != PDF_COLUMN)
        # Margins, divider and table gaps are outside the two flexible columns.
        fixed_width += (20 + self.divider.control.width + 2 * self.heading.padding
                        + (len(heading_columns.controls) - 1) * heading_columns.spacing)
        min_pdf, min_name = 220, 36
        maximum = width - fixed_width - min_pdf - min_name
        # Leave room for dragging even where the extra selection column constrains the table.
        default = min(max(420, width * .46), max(280, maximum - 24))
        self.panel.width = self.divider.fit(default, maximum)
        flexible = width - self.panel.width - fixed_width
        fixed_pdf = flexible * 5 / 7 < min_pdf
        if fixed_pdf == self.fixed_pdf_width:
            return
        self.fixed_pdf_width = fixed_pdf
        rows = [heading_columns, self.hint_strip.content, *(row.content for row in self.rows)]
        for row in rows:
            pdf_cell = row.controls[PDF_COLUMN]
            pdf_cell.width = min_pdf if fixed_pdf else None
            pdf_cell.expand = None if fixed_pdf else 5

    def track_scroll(self, event):
        if self.panel.visible:
            self.offset, self.viewport = event.pixels, event.viewport_dimension

    async def toggle(self, df, event=None):
        if self.opening.button is not None or self.busy() or self.candidate_dialog_open or df.empty:
            return
        if self.panel.visible:
            if event is None or event.control is self.close_button:
                self.close()
                self.page.update()
            return
        if event is not None and event.control is self.close_button:
            return
        request = self.opening.start(self.button)
        try:
            if not await self.opening.ready(request):
                return
            if self.source is not df:
                self.prepare_rows(df)
                self.list.controls = list(self.rows)
            self.resize()
        except asyncio.CancelledError:
            if self.opening.finish(request):
                self.page.update()
            raise
        except Exception as exc:
            self.opening.finish()
            self.invalidate_rows()
            self.report_error(f'プレビューを開けません：{exc}')
            return
        self.opening.finish()
        self.set_visible(True)
        first = next((index for index, path in enumerate(self.paths) if path), 0)
        await self.select(first, scroll=True)
        await self.focus()

    async def refresh_candidate(self, df, row_key):
        self.candidate_dialog_open = False
        if not self.panel.visible:
            return
        self.prepare_rows(df)
        self.list.controls = list(self.rows)
        self.resize()
        self.index = None
        index = next(i for i, (key, _) in enumerate(self.checkboxes) if key == row_key)
        await self.select(index, scroll=True)
        await self.focus()

    def invalidate_rows(self):
        self.source = None
        self.paths = []
        self.checkboxes.clear()
        self.rows = []
        self.list.controls = []
        self.offset, self.viewport = 0, None

    def prepare_rows(self, df):
        self.invalidate_rows()
        rows = []

        def lines(value, *, color=None, max_lines=2):
            return ft.Text(value, size=14, max_lines=max_lines, no_wrap=max_lines == 1, color=color,
                overflow=ft.TextOverflow.ELLIPSIS, tooltip=value or None)

        columns = ['出力可否', '採用PDFパス', '品番', 'PG名', '候補状態', '出力対象', '品名', '材料', '採用PDF重複']
        entries = df.reindex(columns=columns, fill_value='').itertuples(name=None)
        for index, entry in enumerate(entries):
            row_key, eligibility, path, number, pg, result, selected, name, material, duplicate = entry
            eligibility = text_value(eligibility)
            path = text_value(path) if eligibility != '不可' else ''
            self.paths.append(path)
            identity = '\n'.join(filter(None, (text_value(number), text_value(pg))))
            if path:
                folder, filename = self.split_path(path)
                pdf = ft.Column([lines(folder or str(Path(path).parent), max_lines=1),
                                 lines(filename, color=ft.Colors.PRIMARY, max_lines=1)],
                    spacing=0, tight=True)
            else:
                status = text_value(result) if eligibility != '不可' else ''
                pdf = lines(status, color=pdf_status_color(status))

            async def click(event, index=index):
                await self.select(index)
                await self.focus()

            async def change(event, index=index):
                await self.check_row(index, bool(event.control.value))

            checkbox = ft.Checkbox(value=bool(selected), on_change=change) if path else None
            self.checkboxes.append((row_key, checkbox))
            status = '対象' if eligibility == '可' else eligibility
            status_color = {'可': ft.Colors.GREEN_700, '不可': ft.Colors.RED_700}.get(eligibility)
            candidate = self.candidate_button(row_key, result) if eligibility != '不可' else None
            rows.append(ft.Container(self.columns([lines(str(index + 1)),
                lines(' '.join(text_value(name).splitlines())), lines(space_after_thickness(text_value(material))), lines(identity),
                lines(status, color=status_color), candidate, pdf,
                lines(text_value(duplicate) if path else '', max_lines=1), checkbox]),
                padding=6, height=ROW_HEIGHT, on_click=click,
                border=ft.Border(bottom=ft.BorderSide(1, ft.Colors.OUTLINE_VARIANT))))
        self.rows = rows
        self.source = df
        self.fixed_pdf_width = None

    def set_visible(self, visible):
        self.panel.visible = self.listing.visible = self.key_target.visible = self.hint.visible = visible
        self.divider.set_visible(visible)
        if self.on_visibility:
            self.on_visibility(visible)

    def close(self):
        self.opening.finish()
        if not self.panel.visible:
            return
        self.key_repeat.stop()
        self.generation += 1
        self.pending = None
        if self.index is not None:
            self.list.controls[self.index].bgcolor = None
        self.index = None
        self.navigation_focused = False
        self.image.visible = False
        self.set_visible(False)
        self.selection_changed = False

    async def select(self, index, *, scroll=False):
        if not self.can_navigate() or not self.paths:
            return
        index = max(0, min(len(self.paths) - 1, index))
        if self.index == index:
            return
        previous = self.list.controls[self.index] if self.index is not None else None
        if previous is not None:
            previous.bgcolor = None
        self.index = index
        row = self.list.controls[index]
        row.bgcolor = ft.Colors.SECONDARY_CONTAINER
        path = self.paths[index]
        self.generation += 1
        self.pending = (self.generation, path) if path else None
        self.image.visible = False
        self.label.value = f'読込中：{Path(path).name}' if path else 'この行に出力PDFはありません'
        self.page.update()
        if path and not self.loading:
            self.page.run_task(self.load)
        if scroll:
            top = index * ROW_HEIGHT
            viewport = self.viewport or max(ROW_HEIGHT, (self.page.height or 800) - 350)
            offset = max(0, min(top, max(self.offset, top + ROW_HEIGHT - viewport)))
            if offset != self.offset:
                self.offset = offset
                await self.list.scroll_to(offset=offset)

    async def load(self):
        if self.loading:
            return
        self.loading = True
        try:
            while self.pending:
                generation, path = self.pending
                self.pending = None
                try:
                    image = await asyncio.to_thread(self.make_preview, path)
                except Exception as exc:
                    if generation == self.generation:
                        self.label.value = f'プレビューできません：{exc}'
                        self.page.update(self.panel)
                else:
                    if generation == self.generation:
                        self.image.src, self.image.visible = image, True
                        self.label.value = Path(path).name
                        self.page.update(self.panel)
        finally:
            self.loading = False

    async def check_row(self, index, value):
        if not self.can_navigate() or not 0 <= index < len(self.checkboxes):
            return
        row_key, checkbox = self.checkboxes[index]
        if checkbox is not None and self.set_output_target(row_key, value):
            checkbox.value = value
            self.selection_changed = True
            self.page.update()
            await self.focus()

    async def toggle_checked(self):
        if self.index is not None:
            _, checkbox = self.checkboxes[self.index]
            if checkbox is not None:
                await self.check_row(self.index, not checkbox.value)
