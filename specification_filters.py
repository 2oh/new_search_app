"""Multi-select dialogs used by the composite search condition panel."""
import asyncio

import flet as ft

import specification_catalog as catalog


def choose_values(page, title, options, selected, apply_values, *, max_columns=1, empty_label='（直下）'):
    selected = set(selected)
    width = min(1100, max(240, (page.width or 1400) - 120)) if max_columns > 1 else 440
    columns = min(max_columns, max(1, int(width // 200)))
    listing = ft.ListView(width=width, height=380 if columns > 1 else 330, build_controls_on_demand=True)

    def change(event, value):
        if event.control.value:
            selected.add(value)
        else:
            selected.discard(value)

    def draw(event=None):
        needle = (find.value or '').casefold()
        boxes = [ft.Checkbox(label=value or empty_label, value=value in selected, height=36 if columns > 1 else None,
                             on_change=lambda e, v=value: change(e, v))
                 for value in options if needle in (value or empty_label).casefold()]
        if not boxes:
            listing.controls = [ft.Text('該当する選択肢がありません')]
        elif columns == 1:
            listing.controls = boxes
        else:
            block = columns * 10
            listing.controls = [ft.Row([ft.Column(boxes[start:min(start + 10, offset + block)], expand=True, spacing=0)
                for start in range(offset, offset + block, 10)], spacing=12,
                vertical_alignment=ft.CrossAxisAlignment.START) for offset in range(0, len(boxes), block)]
        page.update()

    find = ft.TextField(label='選択肢を絞り込み', on_change=draw)

    def apply(event):
        apply_values(selected)
        page.pop_dialog()
        page.update()

    def clear(event):
        selected.clear()
        draw()

    page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text(title + '（複数選択・未選択はすべて）'),
        content=ft.Column([find, listing], tight=True), actions=[ft.TextButton('選択解除', on_click=clear),
        ft.TextButton('キャンセル', on_click=lambda e: page.pop_dialog()), ft.Button('適用', on_click=apply)]))
    draw()


class SpecificationFilters:
    def __init__(self, owner, database):
        self.owner, self.database = owner, database
        self.selected = {}

    def refresh(self):
        self.owner.refresh_filter_labels()

    def clear(self):
        self.selected.clear()

    async def choose(self, field):
        if self.owner.normal.busy() or self.owner.preview_panel.visible:
            return
        if not self.database.is_file():
            self.owner.message('仕様DBは未取得です。配信後に「最新データ取得」を実行してください。')
            return
        try:
            choices = set(await asyncio.to_thread(catalog.options, self.database, field))
        except Exception as exc:
            self.owner.message(f'仕様DBを読み込めません：{exc}')
            return
        selected = self.selected.get(field, set())
        choices = catalog.sort_options(field, choices | selected)

        def apply(values):
            if values:
                self.selected[field] = values
            else:
                self.selected.pop(field, None)
            self.refresh()

        columns = 3 if field in ('model', 'gvw', 'deck_width', 'headboard_width') else 1
        choose_values(self.owner.page, catalog.FIELDS[field], choices, selected, apply, max_columns=columns)
