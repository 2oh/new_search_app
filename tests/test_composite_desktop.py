from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import composite_desktop as desktop


class SourceSheetTests(unittest.TestCase):
    def setUp(self):
        self.target = Path('C:/test/target.xlsx')
        self.book = SimpleNamespace(FullName=str(self.target))
        self.pythoncom = SimpleNamespace(com_error=RuntimeError)
        self.client = SimpleNamespace()

    def test_active_workbook_does_not_need_its_application_property(self):
        app = SimpleNamespace(Workbooks=[self.book])
        with (patch.object(desktop, 'visible_excel_windows', return_value=[1]),
              patch.object(desktop, 'active_excel', return_value=app),
              patch.object(desktop, 'workbook_in_rot') as rot):
            self.assertEqual(desktop.find_excel_target(self.target, self.pythoncom, self.client), (self.book, app))
        rot.assert_not_called()

    def test_visible_instance_is_checked_for_target_before_using_active_instance(self):
        active = SimpleNamespace(Workbooks=[], Visible=True, Ready=True)
        other = SimpleNamespace(Workbooks=[self.book])
        with (patch.object(desktop, 'visible_excel_windows', return_value=[1, 2]),
              patch.object(desktop, 'active_excel', return_value=active),
              patch.object(desktop, 'workbook_in_rot', return_value=None),
              patch.object(desktop, 'visible_excel_apps', return_value=[other])):
            self.assertEqual(desktop.find_excel_target(self.target, self.pythoncom, self.client), (self.book, other))

    def test_unreachable_visible_excel_does_not_permit_a_new_instance(self):
        with (patch.object(desktop, 'visible_excel_windows', return_value=[1]),
              patch.object(desktop, 'active_excel', return_value=None),
              patch.object(desktop, 'workbook_in_rot', return_value=None),
              patch.object(desktop, 'visible_excel_apps', return_value=[])):
            with self.assertRaises(desktop.ExcelBusyError):
                desktop.find_excel_target(self.target, self.pythoncom, self.client)

    def test_no_running_excel_permits_normal_start(self):
        with (patch.object(desktop, 'visible_excel_windows', return_value=[]),
              patch.object(desktop, 'active_excel', return_value=None),
              patch.object(desktop, 'workbook_in_rot', return_value=None),
              patch.object(desktop, 'visible_excel_apps', return_value=[])):
            self.assertEqual(desktop.find_excel_target(self.target, self.pythoncom, self.client), (None, None))
