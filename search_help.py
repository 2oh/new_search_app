"""Shared hints and contextual help for the two text search modes."""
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


def install_search_help(include_fields, exclude_fields):
    for fields, help_text in ((include_fields, INCLUDE_HELP), (exclude_fields, EXCLUDE_HELP)):
        for field in fields:
            field.tooltip = ft.Tooltip(
                message=help_text,
                text_style=ft.TextStyle(size=HELP_TEXT_SIZE, color=ft.Colors.ON_INVERSE_SURFACE),
                decoration=ft.BoxDecoration(bgcolor=ft.Colors.INVERSE_SURFACE, border_radius=6),
                wait_duration=ft.Duration(milliseconds=800),
                # A click must leave the native hover timer running while the cursor stays in the field.
                tap_to_dismiss=False,
            )
