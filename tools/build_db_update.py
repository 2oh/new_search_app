"""Build the three console updaters and stage the Windows deployment bundle."""

from pathlib import Path
import shutil
import subprocess
import sys


JOBS = {
    'pdf_index_update': 'pdf_index_batch.py',
    'parts_name_ingest_v0.1.4': 'tools/bom_batch_entry.py',
    'specification_update': 'specification_batch.py',
}
CONTENTS = (
    'daily_db_update.cmd', 'manual_db_update.cmd',
    'daily_pdf_index.cmd', 'manual_pdf_index.cmd',
    'daily_bom.cmd', 'manual_bom.cmd',
    'daily_specification.cmd', 'manual_specification.cmd',
    'db_update_config.example.json', 'pdf_index_config.example.json', 'batch_config.example.json',
    'specification_config.example.json',
    'DB_TASK_SETUP.md', 'PDF_INDEX_SETUP.md', 'SPECIFICATION_SETUP.md', 'COMPOSITE_SETUP.md',
)


def main():
    root = Path(__file__).resolve().parents[1]
    build = root / 'build' / 'db-update'
    executables = build / 'executables'
    for name, entry in JOBS.items():
        work = build / name
        work.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onefile',
            '--console', '--name', name, '--distpath', str(executables),
            '--workpath', str(work), '--specpath', str(work),
            '--paths', str(root), str(root / entry),
        ], cwd=root, check=True)

    bundle = root / 'dist' / 'db_update'
    bundle.mkdir(parents=True, exist_ok=True)
    for name in JOBS:
        shutil.copy2(executables / f'{name}.exe', bundle)
    for name in CONTENTS:
        shutil.copy2(root / name, bundle)
    (bundle / 'tools').mkdir(exist_ok=True)
    shutil.copy2(root / 'tools' / 'set_task_delay.ps1', bundle / 'tools')
    print(f'Database update bundle: {bundle}')


if __name__ == '__main__':
    main()
