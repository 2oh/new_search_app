"""Exercise the distributed Windows EXEs and CMDs using only temporary data."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from openpyxl import Workbook, load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

import composite_catalog
import pdf_catalog
from specification_catalog import SOURCE_NAME
import specification_catalog
from test_specification import make_workbook


JOBS = (
    ('pdf_index', 'pdf-latest.json', pdf_catalog.sync),
    ('bom', 'latest.json', composite_catalog.sync),
    ('specification', 'spec-latest.json', specification_catalog.sync),
)


def config(install, name, **entries):
    (install / name).write_text(json.dumps(entries, ensure_ascii=False), encoding='utf-8-sig')


def prepare_data(install):
    source = install.parent / '元データ'
    pdf = source / 'PDF'
    bom = source / '構成部品表' / '架装種別'
    spec = source / '仕様'
    for folder in (pdf, bom, spec):
        folder.mkdir(parents=True)
    (pdf / '00123.pdf').write_bytes(b'filename only')
    workbook = Workbook()
    try:
        worksheet = workbook.active
        worksheet.title = '組立'
        worksheet.append(['品番', 'PG名', '品名', '数量'])
        worksheet.append([None, None, '（親見出し）', None])
        worksheet.append(['00123', 'PG1', 'テスト品', 1])
        workbook.save(bom / '0001 部品表.xlsx')
    finally:
        workbook.close()
    make_workbook(spec / SOURCE_NAME)
    common = {'publish': '../共通 の配信先'}
    config(install, 'pdf_index_config.json', root='../元データ/PDF',
           database='storage/pdf-index.sqlite', logs='logs/pdf', **common)
    config(install, 'batch_config.json', root='../元データ/構成部品表',
           database='storage/bom.sqlite', logs='logs/bom', exclude=[], **common)
    config(install, 'specification_config.json', root='../元データ/仕様',
           logs='logs/specification', **common)


def path_from_manifest(folder, name):
    manifest = json.loads((folder / name).read_text(encoding='utf-8'))
    path = folder / manifest['file']
    assert path.stat().st_size == manifest['size'], manifest
    assert pdf_catalog.digest(path) == manifest['sha256'], manifest
    return path


def run(bundle, legacy_bom_exe=None):
    assert (bundle / 'db_update_config.example.json').is_file()
    for name in ('db_update_config.json', 'pdf_index_config.json',
                 'batch_config.json', 'specification_config.json'):
        assert not (bundle / name).exists(), name
    with TemporaryDirectory(prefix='db-update-') as temp:
        base = Path(temp)
        install = base / '日本語 space & folder'
        shutil.copytree(bundle, install)
        other_cwd = base / '別の開始フォルダ'
        other_cwd.mkdir()
        share = base / '共通 の配信先'
        share.mkdir()

        def command(script, code=0, contains=b''):
            shell = os.environ.get('COMSPEC', r'C:\Windows\System32\cmd.exe')
            process = subprocess.run(f'"{shell}" /d /s /c ""{install / script}""',
                                     cwd=other_cwd, input=b'\r\n', capture_output=True, timeout=90)
            output = process.stdout + process.stderr
            assert process.returncode == code and contains in output, (script, process.returncode, output)

        command('daily_db_update.cmd', 2, b'PDF=2 BOM=2 Specification=2')
        command('manual_db_update.cmd', 2, b'Finished. Exit code: 2')
        prepare_data(install)
        mapping = share / 'assy_name_map.csv'
        mapping.write_text('元シート名,統一ASSY名\n組立,台枠\n', encoding='utf-8-sig')
        if legacy_bom_exe:
            subprocess.run([str(legacy_bom_exe), '--config', str(install / 'batch_config.json')],
                           cwd=other_cwd, capture_output=True, check=True, timeout=90)
            path_from_manifest(share, 'latest.json')
            old_logs = set((install / 'logs/bom').glob('*.log'))

        command('manual_db_update.cmd', contains=b'PDF=0 BOM=0 Specification=0')
        if legacy_bom_exe:
            new_logs = set((install / 'logs/bom').glob('*.log')) - old_logs
            assert len(new_logs) == 1 and '取込 1件／変更なし 0件' in next(iter(new_logs)).read_text(encoding='utf-8')

        for job, manifest, sync in JOBS:
            assert list((install / 'logs' / ('pdf' if job == 'pdf_index' else job)).glob('*.log'))
            assert sync(share, base / f'client-{job}.sqlite')
            original = path_from_manifest(share, manifest)
            old_time = time.time() - 11 * 86400
            os.utime(original, (old_time, old_time))
            command(f'daily_{job}.cmd')
            previous = path_from_manifest(share, manifest)
            assert original != previous and original.exists(), (job, original, previous)
            command(f'manual_{job}.cmd', contains=b'Finished. Exit code: 0')
            assert path_from_manifest(share, manifest) != previous and previous.exists()
            assert not original.exists(), original

        with pdf_catalog.connect(install / 'storage/bom.sqlite', True) as database:
            assert database.execute('SELECT name FROM parts').fetchone()[0] == '（親見出し）\nテスト品'
            assert database.execute("SELECT name FROM sqlite_master WHERE name='assy_aliases'").fetchone() is None
        assert composite_catalog.load_assy_aliases(base / 'client-bom.sqlite') == {'組立': '台枠'}
        inventory = load_workbook(share / 'ASSY名一覧.xlsx', read_only=True)
        try:
            assert [cell.value for cell in inventory.active[2]] == ['組立', 1]
        finally:
            inventory.close()

        bom_before = (share / 'latest.json').read_bytes()
        pdf_before = (share / 'pdf-latest.json').read_bytes()
        spec_before = (share / 'spec-latest.json').read_bytes()
        mapping.write_text('元シート名,統一ASSY名\n組立,台枠\n組立,架台\n', encoding='utf-8')
        (install / 'pdf_index_config.json').unlink()
        command('daily_db_update.cmd', 2, b'PDF=2 BOM=1 Specification=0')
        assert (share / 'latest.json').read_bytes() == bom_before
        assert (share / 'pdf-latest.json').read_bytes() == pdf_before
        assert (share / 'spec-latest.json').read_bytes() != spec_before

        combined = 'db_update_config.json'
        # A broken combined config takes priority over any valid old configs.
        mapping.write_text('元シート名,統一ASSY名\n組立,台枠\n', encoding='utf-8')
        (install / combined).write_text('{}', encoding='utf-8')
        command('daily_db_update.cmd', 1, b'PDF=1 BOM=1 Specification=1')
        config(install, combined, publish='../共通 の配信先', logs='combined logs',
               pdf_index=dict(root='../元データ/PDF', database='storage/pdf-index.sqlite'),
               bom=dict(root='../元データ/構成部品表', database='storage/bom.sqlite',
                        exclude=['../元データ/構成部品表/除外']),
               specification=dict(root='../元データ/仕様', database='storage/specification.sqlite'))
        (install / 'batch_config.json').unlink()
        (install / 'specification_config.json').unlink()

        excluded = base / '元データ/構成部品表/除外'
        excluded.mkdir()
        shutil.copyfile(base / '元データ/構成部品表/架装種別/0001 部品表.xlsx', excluded / '0002 除外.xlsx')
        command('manual_db_update.cmd', contains=b'PDF=0 BOM=0 Specification=0')
        for job, manifest, sync in JOBS:
            previous = path_from_manifest(share, manifest)
            command(f'daily_{job}.cmd')
            assert path_from_manifest(share, manifest) != previous
            command(f'manual_{job}.cmd', contains=b'Finished. Exit code: 0')
            assert sync(share, base / f'combined-client-{job}.sqlite')
        for prefix in ('pdf-index-', 'batch-', 'specification-'):
            assert list((install / 'combined logs').glob(f'{prefix}*.log')), prefix
        with pdf_catalog.connect(install / 'storage/bom.sqlite', True) as database:
            assert database.execute('SELECT COUNT(*) FROM workbooks').fetchone()[0] == 1
        spec_db = install / 'storage/specification.sqlite'
        spec_bytes = spec_db.read_bytes()
        spec_before = (share / 'spec-latest.json').read_bytes()
        assert specification_catalog.validate(spec_db)['count'] == '6'
        spec_source = base / '元データ/仕様' / SOURCE_NAME
        make_workbook(spec_source, duplicate=True)
        command('daily_db_update.cmd', 1, b'PDF=0 BOM=0 Specification=1')
        assert (share / 'spec-latest.json').read_bytes() == spec_before
        assert spec_db.read_bytes() == spec_bytes
        make_workbook(spec_source)
        updated = load_workbook(spec_source)
        try:
            updated.active.cell(4, 2, '0050')
            updated.save(spec_source)
        finally:
            updated.close()
        command('daily_specification.cmd')
        assert '0050' in specification_catalog.vehicle_details(spec_db)
        assert '0050' in specification_catalog.vehicle_details(path_from_manifest(share, 'spec-latest.json'))
        duplicate_config = json.loads((install / combined).read_text(encoding='utf-8-sig'))
        duplicate_config['specification']['database'] = 'storage/../storage/bom.sqlite'
        config(install, combined, **duplicate_config)
        spec_before = (share / 'spec-latest.json').read_bytes()
        bom_before = (share / 'latest.json').read_bytes()
        command('daily_db_update.cmd', 1, b'PDF=0 BOM=1 Specification=1')
        assert (share / 'spec-latest.json').read_bytes() == spec_before
        assert (share / 'latest.json').read_bytes() == bom_before
        duplicate_config['specification']['database'] = 'storage/specification.sqlite'
        duplicate_config['bom']['database'] = 'storage/invalid\0.sqlite'
        config(install, combined, **duplicate_config)
        command('daily_db_update.cmd', 1, b'PDF=0 BOM=1 Specification=0')
        duplicate_config['bom']['database'] = 'storage/bom.sqlite3'
        (install / 'storage/bom.sqlite').rename(install / 'storage/bom.sqlite3')
        config(install, combined, **duplicate_config)
        command('daily_bom.cmd')
        assert (share / 'latest.json').read_bytes() != bom_before
        assert not list(other_cwd.iterdir()), list(other_cwd.iterdir())

    print('PASS: legacy and consolidated configuration; combined and individual EXEs/CMDs; relative configs; '
          'three client syncs; BOM exclusions, ASSY aliases and inventory; retention; '
          'partial failure and preserved publication; specification work DB persistence and rebuild')
    if legacy_bom_exe:
        print('PASS: incrementally updated the work DB built by the legacy BOM EXE')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, default=ROOT / 'dist/db_update')
    parser.add_argument('--legacy-bom-exe', type=Path)
    args = parser.parse_args()
    run(args.bundle.resolve(), args.legacy_bom_exe.resolve() if args.legacy_bom_exe else None)
