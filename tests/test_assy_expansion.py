"""Regression checks for the expansion status and slow-operation timing records."""

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import assy_expansion_log
from composite_rows import CompositeRows


class ExpansionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mode = CompositeRows()
        self.button = SimpleNamespace(content='折りたたむ', disabled=None, update=Mock())
        self.event = SimpleNamespace(control=self.button)
        self.cached = dict(group=dict(occurrences=[{}, {}], pdfs=[]),
                           pdf=SimpleNamespace(controls=[]),
                           assy=SimpleNamespace(content=SimpleNamespace(controls=[self.button])))
        self.mode.row_cache = {'target': self.cached}
        self.mode.results = [self.cached['group']]
        self.mode.expanded_keys = {'target'}
        self.mode.stock_view = False
        self.mode.active_tab = 0
        self.mode.view = SimpleNamespace(visible=True)
        self.mode.preview_panel = SimpleNamespace(visible=False)
        self.mode.normal = SimpleNamespace(busy=lambda: False)
        self.mode.expand_row = Mock()

    async def test_status_is_sent_before_work_and_duplicate_click_is_ignored(self):
        task = asyncio.create_task(self.mode.request_expansion('target', self.event))
        await asyncio.sleep(0)
        self.assertEqual(self.button.content, '折りたたみ中…')
        self.assertTrue(self.button.disabled)
        self.button.update.assert_called_once()
        self.mode.expand_row.assert_not_called()
        await self.mode.request_expansion('target', self.event)
        await task
        self.mode.expand_row.assert_called_once_with('target')
        self.assertEqual(self.button.content, '折りたたむ')
        self.assertIsNone(self.button.disabled)
        self.assertNotIn('expanding', self.cached)

    async def test_leaving_view_clears_status_and_does_not_expand(self):
        self.mode.expanded_keys.clear()
        self.button.content = '… 使用ASSYをすべて表示（2件）'
        task = asyncio.create_task(self.mode.request_expansion('target', self.event))
        await asyncio.sleep(0)
        self.assertEqual(self.button.content, '展開中…')
        self.mode.active_tab = 2
        await task
        self.mode.expand_row.assert_not_called()
        self.assertEqual(self.button.content, '… 使用ASSYをすべて表示（2件）')
        self.assertEqual(self.button.update.call_count, 2)
        self.assertNotIn('expanding', self.cached)

    async def test_failure_restores_button_and_records_timing_without_row_data(self):
        self.mode.expand_row.side_effect = RuntimeError('synthetic failure')
        with (patch('composite_rows.perf_counter', side_effect=[1, 1.04, 1.4]),
              patch('composite_rows.record_slow_expansion') as record):
            with self.assertRaisesRegex(RuntimeError, 'synthetic failure'):
                await self.mode.request_expansion('target', self.event)
        self.assertFalse(record.call_args.kwargs['expanded'])
        self.assertEqual(record.call_args.kwargs['outcome'], 'failed')
        self.assertEqual(record.call_args.kwargs['occurrences'], 2)
        self.assertAlmostEqual(record.call_args.kwargs['work_seconds'], 0.36)
        self.assertEqual(self.button.content, '折りたたむ')
        self.assertEqual(self.button.update.call_count, 2)
        self.assertNotIn('expanding', self.cached)


class ExpansionLogTests(unittest.TestCase):
    def test_only_slow_operations_are_written_rotated_and_path_failures_are_nonfatal(self):
        args = dict(expanded=True, stock_view=False, preview=False, parts=85,
                    occurrences=321, pdfs=3, wait_seconds=0.04, work_seconds=0.21,
                    outcome='completed')
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {'LOCALAPPDATA': tmp}):
            path = Path(tmp) / 'DrawingPdfSearch' / 'assy-expansion.log'
            assy_expansion_log.record_slow_expansion(total_seconds=0.24, **args)
            self.assertFalse(path.exists())
            assy_expansion_log.record_slow_expansion(total_seconds=0.25, **args)
            first = path.read_bytes()
            self.assertEqual(json.loads(first)['assy_occurrences'], 321)
            self.assertEqual(json.loads(first)['total_ms'], 250)
            with patch.object(assy_expansion_log, 'MAX_LOG_BYTES', len(first)):
                assy_expansion_log.record_slow_expansion(total_seconds=0.3, **args)
            self.assertEqual(path.with_suffix('.log.1').read_bytes(), first)
            self.assertEqual(json.loads(path.read_bytes())['total_ms'], 300)
            with patch.dict(os.environ, {'LOCALAPPDATA': str(path)}):
                assy_expansion_log.record_slow_expansion(total_seconds=1, **args)
