"""Shared dimensions and drag handling for PDF previews."""

import flet as ft

TOOLBAR_HEIGHT = 36
TOOLBAR_SPACING = 4
HINT_HEIGHT = 20
BUTTON_GAP = 14
RESULT_ROW_HEIGHT = 72


class PreviewDivider:
    """Keep each mode's adjustment relative to the default for the current window."""

    def __init__(self, page, panel, resize, restore_focus, *, width=10):
        self.page = page
        self.panel = panel
        self.resize = resize
        self.restore_focus = restore_focus
        self.adjustment = 0
        self.default_width = None
        self.drag_start = None
        self.control = ft.GestureDetector(
            content=ft.Container(ft.VerticalDivider(width=width, thickness=1),
                bgcolor=ft.Colors.TRANSPARENT, margin=ft.Margin.only(top=HINT_HEIGHT)),
            width=width, visible=False, mouse_cursor=ft.MouseCursor.RESIZE_COLUMN, drag_interval=30,
            tooltip='左右にドラッグしてPDFプレビューの幅を変更',
            on_horizontal_drag_start=self.start, on_horizontal_drag_update=self.move,
            on_horizontal_drag_end=self.end, on_horizontal_drag_cancel=self.cancel,
        )

    def fit(self, default, maximum):
        self.default_width = default
        minimum = min(280, default)
        return min(max(minimum, default + self.adjustment), max(default, maximum))

    def set_visible(self, visible):
        self.control.visible = visible
        self.drag_start = None

    def start(self, event):
        if self.control.visible and self.default_width is not None:
            self.drag_start = (event.global_position.x, self.panel.width)

    def move(self, event):
        if self.drag_start is None:
            return
        initial_x, initial_width = self.drag_start
        target = initial_width + initial_x - event.global_position.x
        previous_width = self.panel.width
        self.adjustment = target - self.default_width
        self.resize()
        self.adjustment = self.panel.width - self.default_width
        if self.panel.width != previous_width:
            self.page.update()

    async def end(self, event):
        if self.drag_start is not None:
            self.move(event)
            self.drag_start = None
            await self.restore_focus()

    def cancel(self, event):
        self.drag_start = None
