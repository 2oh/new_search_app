"""Read-only details for a single part in the current search result."""
from pathlib import Path

import flet as ft


PDF_PAGE_SIZE = 10


def match_dialog(page, evidence, group, number, close, dismissed):
    key = group['key']
    total = len(evidence.rows[key])
    row_index, pdf_offset = 0, 0
    current = evidence.detail(key, row_index)
    listing = ft.ListView(expand=True, spacing=8, build_controls_on_demand=True)
    position = ft.Text()
    pdf_position = ft.Text()

    def move_row(step):
        nonlocal row_index, pdf_offset, current
        if not 0 <= row_index + step < total:
            return
        row_index += step
        pdf_offset = 0
        current = evidence.detail(key, row_index)
        redraw()
        page.update()

    def move_pdfs(step):
        nonlocal pdf_offset
        offset = pdf_offset + step * PDF_PAGE_SIZE
        if not 0 <= offset < sum(len(paths) for _, paths in current['pdfs']):
            return
        pdf_offset = offset
        redraw()
        page.update()

    earlier = ft.TextButton('前の明細', on_click=lambda e: move_row(-1))
    later = ft.TextButton('次の明細', on_click=lambda e: move_row(1))
    pdf_earlier = ft.TextButton('前のPDF', on_click=lambda e: move_pdfs(-1))
    pdf_later = ft.TextButton('次のPDF', on_click=lambda e: move_pdfs(1))
    pdf_navigation = ft.Row([pdf_earlier, pdf_position, pdf_later], wrap=True)

    def text(value):
        return ft.Text(value, selectable=True)

    found_in_pdfs = '使用' if evidence.pdf_available else '索引を利用できません' if evidence.pdf_names else '未使用'
    includes = evidence.contains if evidence.contains.strip() else '空欄'
    excludes = evidence.excludes if evidence.excludes.strip() else '空欄'
    criteria = ft.Column([
        text(f"項番 {number}  {group['identifier']}  {group['name']}  {group['material']}"),
        text(f'検索文字列  {includes}\n除く文字列  {excludes}'),
        text(f'PDFファイル名からも検索  {found_in_pdfs}'),
        text(f'構成部品表ファイル名からも検索  {"使用" if evidence.workbook_names else "未使用"}'),
    ], spacing=3)

    def redraw():
        position.value = f'明細 {row_index + 1:,} / {total:,}'
        earlier.disabled, later.disabled = row_index == 0, row_index == total - 1
        heading = f"車番 {current['vehicle'] or '未登録'} ／ 元シート {current['sheet']} ／ {current['row']}行"
        info = [text(heading), text(f"表示ASSY  {current['assy']}"),
                text(f"元品名  {current['name'] or '未記載'}"), text(f"元Excel  {current['path']}")]
        if current['bom_match']:
            info.append(text('構成部品表に一致' if current['matches'] else '構成部品表の絞り込み条件に一致'))
            info.extend(text(f'「{term}」  {field}  {value}') for term, field, value in current['matches'])
        pdf_count = sum(len(paths) for _, paths in current['pdfs'])
        if pdf_count:
            info.append(text('PDFファイル名に一致した図面から、明細の品番／PG名を番号で照合'))
            start, remaining = pdf_offset, PDF_PAGE_SIZE
            for number, paths in current['pdfs']:
                if start >= len(paths):
                    start -= len(paths)
                    continue
                for path in paths[start:start + remaining]:
                    info.append(text(f'照合番号 {number}  {Path(path).name}\n{path}'))
                    remaining -= 1
                start = 0
                if not remaining:
                    break
        pdf_navigation.visible = pdf_count > PDF_PAGE_SIZE
        pdf_position.value = f'{pdf_offset + 1:,}–{min(pdf_offset + PDF_PAGE_SIZE, pdf_count):,} / {pdf_count:,}件'
        pdf_earlier.disabled = pdf_offset == 0
        pdf_later.disabled = pdf_offset + PDF_PAGE_SIZE >= pdf_count
        listing.controls = [criteria, *info]

    redraw()
    return ft.AlertDialog(title=ft.Text('検索一致情報'), modal=True, on_dismiss=dismissed,
        content=ft.Column([ft.Row([earlier, position, later], wrap=True), listing, pdf_navigation],
                          width=min(900, max(180, (page.width or 1200) - 100)),
                          height=min(660, max(110, (page.height or 800) - 180)), spacing=6),
        actions=[ft.TextButton('閉じる', on_click=close)])
