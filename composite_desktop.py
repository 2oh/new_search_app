"""Open a source sheet for interactive Excel editing."""
import os
from pathlib import Path
import subprocess
import sys
import uuid


def create_sheet_shortcut(path, sheet_name, directory):
    """The foreground Flet client launches the helper, passing foreground rights."""
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f'元Excelが見つかりません：{path}')
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    try:
        executable = Path(sys.executable)
        arguments = []
        if not getattr(sys, 'frozen', False):
            windowless = executable.with_name('pythonw.exe')
            if windowless.exists():
                executable = windowless
            arguments.append(str(Path(__file__).resolve()))
        arguments += ['--open-sheet', str(path), sheet_name]
        destination = Path(directory) / (uuid.uuid4().hex + '.lnk')
        shortcut = win32com.client.Dispatch('WScript.Shell').CreateShortcut(str(destination))
        shortcut.TargetPath = str(executable)
        shortcut.Arguments = subprocess.list2cmdline(arguments)
        shortcut.WindowStyle = 1
        shortcut.Save()
        shortcut = None
        return destination
    finally:
        pythoncom.CoUninitialize()


def find_open_workbook(path, pythoncom, client):
    target = os.path.normcase(str(path))
    try:
        active = client.GetActiveObject('Excel.Application')
        for book in active.Workbooks:
            if os.path.normcase(book.FullName) == target:
                return book
    except (pythoncom.com_error, AttributeError):
        pass

    # Excel publishes workbook monikers even when another instance owns the
    # application entry. Bind only to a workbook already present in the ROT.
    running = pythoncom.GetRunningObjectTable()
    context = pythoncom.CreateBindCtx(0)
    for moniker in running.EnumRunning():
        try:
            if os.path.normcase(moniker.GetDisplayName(context, None)) != target:
                continue
            book = client.Dispatch(running.GetObject(moniker).QueryInterface(pythoncom.IID_IDispatch))
            if os.path.normcase(book.FullName) == target:
                return book
        except (pythoncom.com_error, AttributeError):
            # A workbook can close between enumeration and lookup.
            continue
    return None


def find_running_excel(pythoncom, client):
    import pywintypes
    import win32con
    import win32gui

    windows = []

    def collect_excel(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and win32gui.GetClassName(hwnd) == 'XLMAIN':
            windows.append(hwnd)
        return True

    win32gui.EnumWindows(collect_excel, None)
    for hwnd in windows:
        sheets = []

        def collect_sheet(child, _):
            if win32gui.IsWindowVisible(child) and win32gui.GetClassName(child) == 'EXCEL7':
                sheets.append(child)
            return True

        try:
            win32gui.EnumChildWindows(hwnd, collect_sheet, None)
        except pywintypes.error:
            continue
        for sheet in sheets:
            try:
                # Excel exposes the Window object through OBJID_NATIVEOM (-16).
                _, result = win32gui.SendMessageTimeout(sheet, win32con.WM_GETOBJECT, 0, -16,
                                                        win32con.SMTO_ABORTIFHUNG, 250)
                dispatch = pythoncom.ObjectFromLresult(result, pythoncom.IID_IDispatch, 0)
                return client.Dispatch(dispatch).Application
            except (pywintypes.error, pythoncom.com_error):
                # The window may have closed or may be busy in a modal dialog.
                continue

    try:
        app = client.GetActiveObject('Excel.Application')
        return app if app.Visible else None
    except pythoncom.com_error as exc:
        if exc.hresult != -2147221021:  # MK_E_UNAVAILABLE
            raise
        return None


def open_sheet(path, sheet_name):
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f'元Excelが見つかりません：{path}')
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    new_app = app = book = sheet = None
    try:
        book = find_open_workbook(path, pythoncom, win32com.client)
        if book is None:
            app = find_running_excel(pythoncom, win32com.client)
            if app is None:
                new_app = app = win32com.client.DispatchEx('Excel.Application')
                app.Visible = True
                app.DisplayAlerts = True
            previous_security, previous_events = app.AutomationSecurity, app.EnableEvents
            try:
                app.AutomationSecurity = 3
                app.EnableEvents = False
                book = app.Workbooks.Open(str(path), UpdateLinks=0, ReadOnly=False, Notify=True)
            finally:
                app.AutomationSecurity = previous_security
                app.EnableEvents = previous_events
        else:
            app = book.Application
        sheet = book.Worksheets(sheet_name)
        book.Activate()
        sheet.Activate()
        app.Visible = True
        if new_app is not None:
            app.UserControl = True
        app.WindowState = -4137
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.ShowWindow(app.Hwnd, 3)
        user32.SetForegroundWindow(app.Hwnd)
    except Exception:
        if new_app is not None and book is None:
            new_app.Quit()
        raise
    finally:
        sheet = book = app = new_app = None
        pythoncom.CoUninitialize()


def run_open_sheet(path, sheet_name):
    try:
        open_sheet(path, sheet_name)
        return 0
    except Exception as exc:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(exc), '元Excelを開けませんでした', 0x10)
        return 1


if __name__ == '__main__':
    index = sys.argv.index('--open-sheet')
    raise SystemExit(run_open_sheet(*sys.argv[index+1:index+3]))
