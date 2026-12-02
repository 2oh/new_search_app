"""Vehicle-specification filters for composite search."""
import asyncio

import flet as ft

import specification_catalog as catalog


class SpecificationFilters:
    def __init__(self, owner, database):
        self.owner, self.page, self.database = owner, owner.page, database
        self.selected = {}
        self.toggle_button = ft.OutlinedButton('仕様条件を表示', on_click=self.toggle, width=170)
        self.summary = ft.Text(size=12)
        self.buttons = {field: ft.OutlinedButton(label, width=220,
            on_click=self.pick_handler(field)) for field, label in catalog.FIELDS.items()}
        self.fields = ft.Row(list(self.buttons.values()), wrap=True, spacing=6, run_spacing=6, visible=False)
        self.view = ft.Column([ft.Row([self.toggle_button, self.summary], wrap=True), self.fields], spacing=6)
        self.refresh()

    def pick_handler(self, field):
        async def pick(event):
            await self.choose(field)
        return pick

    def refresh(self):
        self.toggle_button.content = '仕様条件を閉じる' if self.fields.visible else '仕様条件を表示'
        for field, button in self.buttons.items():
            selected = self.selected.get(field, ())
            label = catalog.FIELDS[field]
            button.content = f'{label}（{len(selected)}）' if selected else label
            button.tooltip = '、'.join(sorted(selected)) or None
        if self.selected:
            self.summary.value = f'仕様条件 {len(self.selected)}項目'
        else:
            self.summary.value = '仕様DB未取得' if not self.database.is_file() else '仕様条件なし'
        self.summary.tooltip = '\n'.join(f'{catalog.FIELDS[field]}：{"、".join(sorted(values))}'
                                         for field, values in self.selected.items()) or None

    def clear(self):
        self.selected.clear()
        self.refresh()

    def toggle(self, event=None):
        self.fields.visible = not self.fields.visible
        self.refresh()
        self.page.update()

    async def choose(self, field):
        if self.owner.normal.busy():
            return
        if not self.database.is_file():
            self.owner.message('仕様DBは未取得です。配信後に「最新データ取得」を実行してください。')
            return
        try:
            choices = set(await asyncio.to_thread(catalog.options, self.database, field))
        except Exception as exc:
            self.owner.message(f'仕様DBを読み込めません：{exc}')
            return
        chosen = set(self.selected.get(field, ()))
        choices = catalog.sort_options(field, choices | chosen)
        listing = ft.ListView(width=440, height=330, build_controls_on_demand=True)

        def change(event, value):
            if event.control.value:
                chosen.add(value)
            else:
                chosen.discard(value)

        def draw(event=None):
            needle = (find.value or '').casefold()
            listing.controls = [ft.Checkbox(label=value, value=value in chosen,
                                            on_change=lambda e, v=value: change(e, v))
                                for value in choices if needle in value.casefold()]
            if not listing.controls:
                listing.controls = [ft.Text('該当する選択肢がありません')]
            self.page.update()

        find = ft.TextField(label='選択肢を絞り込み', on_change=draw)

        def apply(event):
            if chosen:
                self.selected[field] = chosen
            else:
                self.selected.pop(field, None)
            self.refresh()
            self.page.pop_dialog()
            self.page.update()

        def clear(event):
            chosen.clear()
            draw()

        dialog = ft.AlertDialog(modal=True, title=ft.Text(catalog.FIELDS[field] + '（複数選択）'),
            content=ft.Column([find, listing], tight=True), actions=[ft.TextButton('選択解除', on_click=clear),
            ft.TextButton('キャンセル', on_click=lambda e: self.page.pop_dialog()), ft.Button('適用', on_click=apply)])
        self.page.show_dialog(dialog)
        draw()
