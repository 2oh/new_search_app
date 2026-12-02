"""Confirmation shared by the three stock lists."""
import flet as ft


def confirm_stock_removal(page, stock_name, count, all_items, apply):
    action = '全削除' if all_items else '削除'

    async def confirm(event):
        page.pop_dialog()
        await apply()

    page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text(f'{stock_name}の{count:,}件を{action}しますか？'),
        content=ft.Text('ストックから登録を外します。元のPDF・Excelファイルは残ります。'),
        actions=[ft.TextButton('キャンセル', on_click=lambda e: page.pop_dialog()),
                 ft.Button(action, on_click=confirm)]))
