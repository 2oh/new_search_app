"""Shared hints and contextual help for the two text search modes."""
import asyncio

import flet as ft


INCLUDE_HINT = '空白区切りでAND検索（例："ab c"）'
EXCLUDE_HINT = '空白区切り・いずれか一致で除外'

QUOTED_TERM_HELP = '空白を含む語は " " で囲みます（例："ab c"）。'
INCLUDE_HELP = '\n'.join((
    '空白で区切り（例：Ａ Ｂ Ｃ）、ＡＢＣ全てを含むものを検索します。語順は問いません。',
    QUOTED_TERM_HELP,
    '',
    '語末に $ を付けると、直後に英数字が続く一致を除きます。',
))
EXCLUDE_HELP = '\n'.join((
    '空白で区切り（例：Ａ Ｂ Ｃ）、ＡＢＣのいずれかを含むものを除外します。',
    QUOTED_TERM_HELP,
    '',
    '語末に $ を付けると、直後に英数字が続かない一致だけで除外します。',
))
HELP_TEXT_SIZE = 16
CLICK_HELP_SECONDS = 5


def install_search_help(page, include_fields, exclude_fields):
    message = ft.Text(size=HELP_TEXT_SIZE, color=ft.Colors.ON_INVERSE_SURFACE)
    popup = ft.Container(visible=False, left=12, right=12, bottom=12,
                         alignment=ft.Alignment.CENTER, ignore_interactions=True,
                         content=ft.Container(width=820, padding=12, border_radius=6,
                                              bgcolor=ft.Colors.INVERSE_SURFACE, content=message))
    page.overlay.append(popup)
    hide_timer = None

    def dismiss():
        nonlocal hide_timer
        hide_timer = None
        popup.visible = False
        page.update(popup)

    async def show(event):
        nonlocal hide_timer
        if hide_timer is not None:
            hide_timer.cancel()
        message.value = event.control.tooltip.message
        popup.visible = True
        page.update(popup)
        hide_timer = asyncio.get_running_loop().call_later(CLICK_HELP_SECONDS, dismiss)

    for fields, help_text in ((include_fields, INCLUDE_HELP), (exclude_fields, EXCLUDE_HELP)):
        for field in fields:
            field.tooltip = ft.Tooltip(
                message=help_text,
                text_style=ft.TextStyle(size=HELP_TEXT_SIZE, color=ft.Colors.ON_INVERSE_SURFACE),
                decoration=ft.BoxDecoration(bgcolor=ft.Colors.INVERSE_SURFACE, border_radius=6),
                wait_duration=ft.Duration(milliseconds=800),
            )
            field.always_call_on_tap = True
            field.on_click = show
