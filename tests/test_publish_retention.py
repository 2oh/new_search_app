import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from bom_batch import catalog as bom_catalog, storage as bom_storage
import pdf_catalog
import specification_batch
import specification_catalog
from test_specification import make_workbook


class PublishRetentionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.publication = self.root / 'share'
        self.now = int(time.time())

    def database(self, publisher):
        database = self.root / f'{publisher.__name__}.sqlite'
        if publisher is pdf_catalog:
            pdfs = self.root / 'pdfs'
            pdfs.mkdir()
            (pdfs / 'fixture.pdf').touch()
            pdf_catalog.ingest(pdfs, database)
        elif publisher is specification_batch:
            workbook = self.root / specification_catalog.SOURCE_NAME
            make_workbook(workbook)
            specification_catalog.build(workbook, database)
        else:
            with bom_catalog.connect(database) as db:
                db.executescript(bom_catalog.SCHEMA)
                db.executemany('INSERT INTO metadata VALUES(?, ?)', (
                    ('version', str(bom_catalog.VERSION)), ('root', str(self.root)),
                    ('updated', '2026-11-19T00:00:00+00:00')))
                db.commit()
        return database

    def age(self, path, days):
        value = self.now - days * 86400
        os.utime(path, (value, value))

    def published(self, manifest_name, folder):
        return folder / json.loads((folder / manifest_name).read_text(encoding='utf-8'))['file']

    def test_each_publisher_retains_current_previous_and_ten_days(self):
        families = ((pdf_catalog, 'pdf-latest.json', 'pdf-catalog'),
                    (bom_storage, 'latest.json', 'catalog'),
                    (specification_batch, 'spec-latest.json', 'spec-catalog'))
        for publisher, manifest_name, prefix in families:
            with self.subTest(family=prefix):
                folder = self.publication / prefix
                database = self.database(publisher)
                publisher.publish(database, folder)
                expired = self.published(manifest_name, folder)
                self.age(expired, 11)
                publisher.publish(database, folder)
                previous = self.published(manifest_name, folder)
                self.assertTrue(expired.is_file())
                self.age(previous, 11)

                kept = [folder / f'{prefix}-{"a" * 32}.sqlite',  # exactly ten days
                        folder / f'{prefix}-{"b" * 32}.sqlite',  # younger
                        folder / f'.{prefix}-{"c" * 32}.sqlite',  # in-flight file
                        folder / f'{prefix}-backup.sqlite',
                        folder / f'{prefix}-{"D" * 32}.sqlite',
                        folder / f'{prefix}-{"e" * 32}.sqlite-wal',
                        folder / 'index.sqlite']
                for _, _, other_prefix in families:
                    if other_prefix != prefix:
                        kept.append(folder / f'{other_prefix}-{"f" * 32}.sqlite')
                for index, path in enumerate(kept):
                    path.write_bytes(b'unrelated')
                    self.age(path, (10, 9)[index] if index < 2 else 11)
                like_db_directory = folder / f'{prefix}-{"1" * 32}.sqlite'
                like_db_directory.mkdir()
                self.age(like_db_directory, 11)

                with patch('publish_retention.time') as clock:
                    clock.time.return_value = self.now
                    publisher.publish(database, folder)
                current = self.published(manifest_name, folder)
                self.assertNotEqual(previous, current)
                self.assertTrue(current.is_file())
                self.assertTrue(previous.is_file())
                self.assertFalse(expired.exists())
                self.assertTrue(like_db_directory.is_dir())
                self.assertTrue(all(path.read_bytes() == b'unrelated' for path in kept))

    def test_publish_validation_and_manifest_failure_skip_expiry(self):
        database = self.database(pdf_catalog)
        folder = self.publication
        pdf_catalog.publish(database, folder)
        old = self.published(pdf_catalog.MANIFEST, folder)
        self.age(old, 15)
        pdf_catalog.publish(database, folder)
        previous = self.published(pdf_catalog.MANIFEST, folder)
        for attr in ('validate', 'save_json'):
            with self.subTest(failed_step=attr):
                with patch.object(pdf_catalog, attr, side_effect=OSError('test failure')):
                    with self.assertRaisesRegex(OSError, 'test failure'):
                        pdf_catalog.publish(database, folder)
                self.assertEqual(previous, self.published(pdf_catalog.MANIFEST, folder))
                self.assertEqual({old, previous}, set(folder.glob('*.sqlite')))

    def test_unknown_previous_preserves_old_files(self):
        database = self.database(pdf_catalog)
        for condition in ('missing', 'malformed', 'missing snapshot'):
            folder = self.publication / condition
            with self.subTest(condition=condition):
                pdf_catalog.publish(database, folder)
                old = self.published(pdf_catalog.MANIFEST, folder)
                self.age(old, 12)
                manifest = folder / pdf_catalog.MANIFEST
                if condition == 'missing':
                    manifest.unlink()
                elif condition == 'malformed':
                    manifest.write_text('not json', encoding='utf-8')
                else:
                    manifest.write_text(json.dumps(dict(file=f'pdf-catalog-{"1" * 32}.sqlite')),
                                        encoding='utf-8')
                pdf_catalog.publish(database, folder)
                self.assertTrue(old.is_file())
                self.assertTrue(self.published(pdf_catalog.MANIFEST, folder).is_file())

    def test_manifest_write_error_after_switch_keeps_all_generations(self):
        database = self.database(pdf_catalog)
        folder = self.publication
        pdf_catalog.publish(database, folder)
        old = self.published(pdf_catalog.MANIFEST, folder)
        self.age(old, 15)
        pdf_catalog.publish(database, folder)
        previous = self.published(pdf_catalog.MANIFEST, folder)
        save_json = pdf_catalog.save_json

        def save_then_fail(path, value):
            save_json(path, value)
            raise OSError('test failure after replace')

        messages = []
        with patch.object(pdf_catalog, 'save_json', save_then_fail):
            current = pdf_catalog.publish(database, folder, messages.append)
        self.assertEqual(current['file'], self.published(pdf_catalog.MANIFEST, folder).name)
        self.assertEqual({old, previous, folder / current['file']}, set(folder.glob('*.sqlite')))
        self.assertTrue(any('公開を確認し、整理を見送りました' in message for message in messages))

    def test_family_lock_conflict_preserves_old_manifest_and_snapshots(self):
        database = self.database(pdf_catalog)
        folder = self.publication
        pdf_catalog.publish(database, folder)
        previous = self.published(pdf_catalog.MANIFEST, folder)
        lock = (folder / pdf_catalog.MANIFEST).with_suffix('.publish.lock')
        with pdf_catalog.operation_lock(lock):
            with self.assertRaises(RuntimeError):
                pdf_catalog.publish(database, folder)
            self.assertEqual(previous, self.published(pdf_catalog.MANIFEST, folder))
            self.assertEqual([previous], list(folder.glob('*.sqlite')))

    def test_expiry_error_keeps_successfully_published_snapshot(self):
        database = self.database(pdf_catalog)
        folder = self.publication
        pdf_catalog.publish(database, folder)
        previous = self.published(pdf_catalog.MANIFEST, folder)
        messages = []
        with patch('publish_retention._remove_expired', side_effect=OSError('unavailable')):
            manifest = pdf_catalog.publish(database, folder, messages.append)
        current = self.published(pdf_catalog.MANIFEST, folder)
        self.assertEqual(manifest['file'], current.name)
        self.assertNotEqual(previous, current)
        self.assertTrue(current.is_file())
        self.assertTrue(previous.is_file())
        self.assertTrue(any('整理を完了できませんでした' in message for message in messages))
