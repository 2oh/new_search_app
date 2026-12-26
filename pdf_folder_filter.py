"""Folder hierarchy selection dialog for PDF filename search."""
from collections import defaultdict
from unicodedata import normalize

import flet as ft


def folder_search_text(value):
    return normalize('NFKC', value).casefold()


class FolderFilter:
    def __init__(self, page):
        self.page = page
        self.draft, self.expanded = set(), set()
        self.matches = self.on_apply = self.dialog = None
        self.children, self.counts = {}, {}
        self.folder_query = ''

    @property
    def is_open(self):
        return self.dialog is not None

    def open(self, matches, selected, *, on_apply):
        self.close()
        self.matches = matches
        self.on_apply = on_apply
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
        height = max(180, (self.page.height or 900) - 150)
        width = min(960, max(360, (self.page.width or 1400) - 140))
        self.listing = ft.ListView(expand=True, spacing=0, build_controls_on_demand=True)
        search = ft.TextField(label='フォルダ名で絞り込み', dense=True, on_change=self.filter_names)
        self.count_label = ft.Text(size=13)
        self.apply_button = ft.Button('適用', on_click=self.apply)

        def dismissed(event):
            if self.dialog is dialog:
                self.clear()

        dialog = ft.AlertDialog(title=ft.Text('フォルダで絞り込み'), modal=True, on_dismiss=dismissed,
            inset_padding=ft.Padding.symmetric(horizontal=40, vertical=12),
            content=ft.Column([ft.Text('複数選択できます。親フォルダを選ぶと配下も対象になります。', size=13),
                               search, self.listing, self.count_label], width=width, height=height, spacing=4),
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
        self.folder_query = ''

    def dismiss(self, event=None):
        self.close()

    def apply(self, event=None):
        if self.is_open and not self.apply_button.disabled:
            self.on_apply(set(self.draft))

    def expand(self, node):
        if self.folder_query:
            return
        self.expanded.remove(node) if node in self.expanded else self.expanded.add(node)
        self.refresh()

    def filter_names(self, event):
        self.folder_query = folder_search_text(event.control.value or '').strip()
        self.refresh()

    def select(self, node, value):
        if value:
            if node:
                self.draft.difference_update(child for child in tuple(self.draft) if child[:len(node)] == node)
            self.draft.add(node)
        else:
            self.draft.discard(node)
        self.refresh()

    def row(self, node, *, has_children=False, expanded=False):
        name = node[-1] if node else '（検索先直下）'
        inherited = any(node[:depth] in self.draft for depth in range(1, len(node)))
        arrow = ft.Container(width=32)
        if has_children:
            if self.folder_query:
                arrow = ft.Container(ft.Icon(ft.Icons.EXPAND_MORE, size=20), width=32, height=32,
                                     alignment=ft.Alignment.CENTER)
            else:
                arrow = ft.IconButton(ft.Icons.EXPAND_MORE if expanded else ft.Icons.CHEVRON_RIGHT,
                    on_click=lambda e: self.expand(node), width=32, height=32, tooltip='開閉')
        checkbox = ft.Checkbox(value=node in self.draft or inherited, disabled=inherited,
            on_change=lambda e: self.select(node, bool(e.control.value)))
        return ft.Row([ft.Container(width=min(192, 16 * max(0, len(node) - 1))), arrow, checkbox,
            ft.Text(name, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                    tooltip=' / '.join(node) or name), ft.Text(f'{self.counts[node]:,}件')], spacing=4)

    def refresh(self):
        if not self.is_open:
            return
        children, expanded = self.children, self.expanded
        rows = [self.row(())] if () in self.counts and not self.folder_query else []
        if self.folder_query:
            # Expand only the ancestors of matches, leaving the normal tree's expansion untouched.
            visible = {
                node[:depth]
                for node in self.counts
                if node and self.folder_query in folder_search_text(node[-1])
                for depth in range(1, len(node) + 1)
            }
            children = {parent: [node for node in nodes if node in visible]
                        for parent, nodes in self.children.items() if not parent or parent in visible}
            expanded = visible
        pending = list(reversed(children.get((), ())))
        while pending:
            node = pending.pop()
            descendants = children.get(node, ())
            rows.append(self.row(node, has_children=bool(descendants), expanded=node in expanded))
            if node in expanded:
                pending.extend(reversed(descendants))
        self.listing.controls = rows or [ft.Text('該当するフォルダがありません', size=13)]
        count = self.matches.count(self.draft)
        self.count_label.value = f'対象 {count:,}件'
        self.page.update()

    def reset(self, event=None):
        self.draft.clear()
        self.refresh()
