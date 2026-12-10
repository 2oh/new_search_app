"""Folder hierarchy selection dialog for PDF filename search."""
from collections import defaultdict

import flet as ft


class FolderFilter:
    def __init__(self, page, limit):
        self.page, self.limit = page, limit
        self.draft, self.expanded = set(), set()
        self.matches = self.on_apply = self.dialog = None
        self.require_folder = False
        self.children, self.counts = {}, {}

    @property
    def is_open(self):
        return self.dialog is not None

    def open(self, matches, selected, *, require_folder, on_apply, on_dismiss=None):
        self.close()
        self.matches = matches
        self.on_apply = on_apply
        self.require_folder = require_folder
        children = defaultdict(set)
        counts = defaultdict(int)
        for folder, records in matches.by_folder.items():
            if not folder:
                counts[()] = len(records)
            for depth in range(1, len(folder) + 1):
                node = folder[:depth]
                children[node[:-1]].add(node)
                counts[node] += len(records)
        self.counts = counts
        self.children = {parent: sorted(folders, key=lambda node: (node[-1].casefold(), node[-1]))
                         for parent, folders in children.items()}
        self.draft = set(selected).intersection(counts)
        self.expanded = {folder[:depth] for folder in self.draft for depth in range(1, len(folder))}
        height = min(800, max(260, (self.page.height or 900) - 200))
        width = min(960, max(360, (self.page.width or 1400) - 140))
        self.listing = ft.ListView(height=height - 46, spacing=0, build_controls_on_demand=True)
        self.count_label = ft.Text(size=13)
        self.apply_button = ft.Button('適用', on_click=self.apply)

        async def dismissed(event):
            if self.dialog is dialog:
                self.clear()
            if on_dismiss:
                await on_dismiss()

        dialog = ft.AlertDialog(title=ft.Text('フォルダで絞り込み'), modal=True, on_dismiss=dismissed,
            content=ft.Column([ft.Text('複数選択できます。親フォルダを選ぶと配下も対象になります。', size=13),
                               self.listing, self.count_label], width=width, height=height, spacing=4),
            actions=[ft.TextButton('選択解除', on_click=self.reset),
                     ft.TextButton('閉じる', on_click=self.dismiss), self.apply_button])
        self.dialog = dialog
        self.refresh()
        self.page.show_dialog(dialog)

    def close(self):
        if self.is_open:
            self.clear()
            self.page.pop_dialog()

    def clear(self):
        self.dialog = self.matches = self.on_apply = None
        self.draft.clear()
        self.expanded.clear()
        self.children, self.counts = {}, {}

    def dismiss(self, event=None):
        self.close()

    def apply(self, event=None):
        if self.is_open and not self.apply_button.disabled:
            self.on_apply(set(self.draft))

    def expand(self, node):
        self.expanded.remove(node) if node in self.expanded else self.expanded.add(node)
        self.refresh()

    def select(self, node, value):
        if value:
            if node:
                self.draft.difference_update(child for child in tuple(self.draft) if child[:len(node)] == node)
            self.draft.add(node)
        else:
            self.draft.discard(node)
        self.refresh()

    def row(self, node):
        name = node[-1] if node else '（検索先直下）'
        inherited = any(node[:depth] in self.draft for depth in range(1, len(node)))
        arrow = (ft.IconButton(ft.Icons.EXPAND_MORE if node in self.expanded else ft.Icons.CHEVRON_RIGHT,
                    on_click=lambda e: self.expand(node), width=32, height=32, tooltip='開閉')
                 if node and node in self.children else ft.Container(width=32))
        checkbox = ft.Checkbox(value=node in self.draft or inherited, disabled=inherited,
            on_change=lambda e: self.select(node, bool(e.control.value)))
        return ft.Row([ft.Container(width=min(192, 16 * max(0, len(node) - 1))), arrow, checkbox,
            ft.Text(name, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                    tooltip=' / '.join(node) or name), ft.Text(f'{self.counts[node]:,}件')], spacing=4)

    def refresh(self):
        if not self.is_open:
            return
        rows = [self.row(())] if () in self.counts else []
        pending = list(reversed(self.children.get((), ())))
        while pending:
            node = pending.pop()
            rows.append(self.row(node))
            if node in self.expanded:
                pending.extend(reversed(self.children.get(node, ())))
        self.listing.controls = rows or [ft.Text('該当するフォルダがありません', size=13)]
        count = self.matches.count(self.draft)
        needs_folder = self.require_folder and not self.draft
        self.apply_button.disabled = needs_folder or count > self.limit
        self.count_label.value = (f'フォルダを選択（索引の該当 {count:,}件）' if needs_folder else
            f'対象 {count:,}件' + (f'（{self.limit}件以下に絞ってください）' if count > self.limit else ''))
        self.page.update()

    def reset(self, event=None):
        self.draft.clear()
        self.refresh()
