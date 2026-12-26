"""Open a source sheet for interactive Excel editing."""
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import uuid


EXCEL_BUSY = 'Excelを操作できません。セルの入力を終えるか、ダイアログを閉じてから、使用ASSYを開き直してください。'
EXCEL_BUSY_CODES = {0x80010001, 0x8001010A, 0x800AC472}


class ExcelBusyError(RuntimeError):
    def __init__(self):
        super().__init__(EXCEL_BUSY)


def sheet_open_logger():
    logger = logging.getLogger(__name__ + '.open-sheet')
    if not logger.handlers:
        try:
            local = Path(os.environ.get('LOCALAPPDATA') or Path.home())
            path = local / 'DrawingPdfSearch' / 'open-sheet.log'
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(path, maxBytes=256 * 1024, backupCount=1, encoding='utf-8')
            handler.setFormatter(logging.Formatter('%(asctime)s %(process)d %(message)s'))
            logger.addHandler(handler)
            logger.setLevel(logging.INFO)
            logger.propagate = False
        except OSError:
            logger.addHandler(logging.NullHandler())
    return logger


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


def workbook_in(app, path):
    target = os.path.normcase(str(path))
    return next((book for book in app.Workbooks if os.path.normcase(book.FullName) == target), None)


def active_excel(pythoncom, client):
    try:
        return client.GetActiveObject('Excel.Application')
    except pythoncom.com_error as exc:
        if exc.hresult != -2147221021:  # MK_E_UNAVAILABLE
            raise
        return None


def workbook_in_rot(path, pythoncom, client):
    target = os.path.normcase(str(path))
    running = pythoncom.GetRunningObjectTable()
    context = pythoncom.CreateBindCtx(0)
    for moniker in running.EnumRunning():
        try:
            if os.path.normcase(moniker.GetDisplayName(context, None)) != target:
                continue
            book = client.Dispatch(running.GetObject(moniker).QueryInterface(pythoncom.IID_IDispatch))
            if os.path.normcase(book.FullName) == target:
                return book, book.Application
        except (pythoncom.com_error, AttributeError):
            # A workbook can close between enumeration and lookup.
            continue
    return None


def visible_excel_windows():
    import win32gui

    windows = []

    def collect_excel(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and win32gui.GetClassName(hwnd) == 'XLMAIN':
            windows.append(hwnd)
        return True

    win32gui.EnumWindows(collect_excel, None)
    return windows


def visible_excel_apps(pythoncom, client, windows):
    import pywintypes
    import win32con
    import win32gui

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
                app = client.Dispatch(dispatch).Application
            except (pywintypes.error, pythoncom.com_error, AttributeError):
                # The window may have closed or may be busy in a modal dialog.
                continue

            yield app
            break


def find_excel_target(path, pythoncom, client):
    windows = visible_excel_windows()
    active = usable = None
    automation_unavailable = False
    try:
        active = active_excel(pythoncom, client)
        if active is not None:
            book = workbook_in(active, path)
            if book is not None:
                return book, active
            if active.Visible and active.Ready:
                usable = active
    except AttributeError:
        # An incomplete automation object can still have a native window.
        automation_unavailable = True
    existing = workbook_in_rot(path, pythoncom, client)
    if existing is not None:
        return existing
    for app in visible_excel_apps(pythoncom, client, windows):
        try:
            book = workbook_in(app, path)
            if book is not None:
                return book, app
            if usable is None and app.Ready:
                usable = app
        except (pythoncom.com_error, AttributeError):
            continue
    if usable is not None:
        return None, usable
    if windows or active is not None or automation_unavailable:
        raise ExcelBusyError()
    return None, None


def excel_executable():
    import winreg

    key_path = r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\excel.exe'
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (0, winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, key_path, 0, winreg.KEY_READ | view) as key:
                    executable = Path(winreg.QueryValue(key, None).strip('"'))
                    if executable.is_file():
                        return executable
            except FileNotFoundError:
                continue
    raise FileNotFoundError('Excelの通常起動先を取得できません。Excelを先に起動してから、使用ASSYを開いてください。')


def start_excel(bootstrap_path, pythoncom, client):
    from openpyxl import Workbook

    executable = excel_executable()
    workbook = Workbook()
    try:
        workbook.save(bootstrap_path)
    finally:
        workbook.close()
    # A workbook makes the native object model available during normal startup.
    command = [str(executable), str(bootstrap_path)]
    if getattr(sys, 'frozen', False):
        import ctypes

        # Excel must use its own DLLs and must not hold the one-file bundle open.
        set_dll_directory = ctypes.WinDLL('kernel32', use_last_error=True).SetDllDirectoryW
        set_dll_directory.argtypes = [ctypes.c_wchar_p]
        if not set_dll_directory(None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            subprocess.Popen(command)
        finally:
            set_dll_directory(sys._MEIPASS)
    else:
        subprocess.Popen(command)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            book, app = find_excel_target(bootstrap_path, pythoncom, client)
            if book is not None:
                return book, app
        except (ExcelBusyError, pythoncom.com_error):
            # The first workbook may not be registered until startup finishes.
            pass
        time.sleep(0.2)
    raise TimeoutError('Excelの起動完了を確認できませんでした。Excelの画面を確認してから、使用ASSYを開き直してください。')


def open_sheet(path, sheet_name):
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f'元Excelが見つかりません：{path}')
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    startup_dir = bootstrap = app = book = sheet = None
    logger = sheet_open_logger()
    started = time.monotonic()
    stage = 'locate_excel'
    try:
        logger.info('%s begin', stage)
        book, app = find_excel_target(path, pythoncom, win32com.client)
        logger.info('%s done target=%s', stage, 'open' if book is not None else 'running' if app is not None else 'closed')
        if app is None:
            stage = 'start_excel'
            logger.info('%s begin', stage)
            startup_dir = TemporaryDirectory(prefix='drawing-pdf-excel-', ignore_cleanup_errors=True)
            bootstrap_path = Path(startup_dir.name) / f'Excel起動用-{uuid.uuid4().hex[:8]}.xlsx'
            bootstrap, app = start_excel(bootstrap_path, pythoncom, win32com.client)
            logger.info('%s done', stage)
            stage = 'locate_target_after_start'
            logger.info('%s begin', stage)
            book, target_app = find_excel_target(path, pythoncom, win32com.client)
            if book is not None:
                app = target_app
            logger.info('%s done', stage)
        stage = 'check_excel_ready'
        if not app.Ready:
            raise ExcelBusyError()
        if book is None:
            stage = 'open_workbook'
            logger.info('%s begin', stage)
            previous_security, previous_events = app.AutomationSecurity, app.EnableEvents
            try:
                app.AutomationSecurity = 3
                app.EnableEvents = False
                book = app.Workbooks.Open(str(path), UpdateLinks=0, ReadOnly=False, Notify=True)
            finally:
                try:
                    app.EnableEvents = previous_events
                finally:
                    app.AutomationSecurity = previous_security
            logger.info('%s done', stage)
        stage = 'activate_sheet'
        logger.info('%s begin', stage)
        if bootstrap is not None and bootstrap.Saved:
            bootstrap.Close(False)
            bootstrap = None
        sheet = book.Worksheets(sheet_name)
        book.Activate()
        sheet.Activate()
        app.Visible = True
        app.WindowState = -4137
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.ShowWindow(app.Hwnd, 3)
        user32.SetForegroundWindow(app.Hwnd)
        logger.info('%s done elapsed_ms=%d', stage, (time.monotonic() - started) * 1000)
    except Exception as exc:
        hresult = getattr(exc, 'hresult', None)
        logger.info('%s failed error=%s hresult=%s elapsed_ms=%d', stage, type(exc).__name__, hresult,
                    (time.monotonic() - started) * 1000)
        if hresult is not None and (hresult & 0xFFFFFFFF) in EXCEL_BUSY_CODES:
            raise ExcelBusyError() from exc
        if isinstance(exc, AttributeError):
            raise ExcelBusyError() from exc
        raise
    finally:
        try:
            if bootstrap is not None and bootstrap.Saved:
                bootstrap.Close(False)
        except (pythoncom.com_error, AttributeError):
            # Excel may have closed the temporary book while showing an error.
            pass
        finally:
            sheet = book = app = bootstrap = None
            if startup_dir is not None:
                startup_dir.cleanup()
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
