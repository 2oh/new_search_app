"""Atomic JSON persistence and immutable SQLite snapshot distribution."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import tempfile
import uuid
import time
from .catalog import connect, validate, metadata
from .assy_names import MAP_FILENAME, read_assy_name_map
from publish_retention import commit_publication


def save_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as f:
            name = f.name
            json.dump(data,f,ensure_ascii=False,indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        if name:
            Path(name).unlink(missing_ok=True)


def digest(path):
    with open(path,'rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


@contextmanager
def lock(path):
    """OS-held lock, released automatically after a crash (Windows)."""
    import msvcrt
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path,'a+b') as f:
        if f.tell() == 0:
            f.write(b'0')
            f.flush()
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError('同じ処理が既に実行中です') from exc
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)


def publish(database, folder, report=None):
    diagnostic = report or (lambda message: None)
    def report(message):
        # Diagnostic output must never invalidate an already committed manifest.
        try:
            diagnostic(message)
        except Exception:
            pass
    started = time.monotonic()
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    aliases = read_assy_name_map(folder/MAP_FILENAME)
    name = f'catalog-{uuid.uuid4().hex}.sqlite'
    staged = folder / f'.{name}'
    try:
        with connect(database, True) as source:
            page_count = source.execute('PRAGMA page_count').fetchone()[0]
            page_size = source.execute('PRAGMA page_size').fetchone()[0]
            free_pages = source.execute('PRAGMA freelist_count').fetchone()[0]
        report(f'公開診断：元DB {Path(database).stat().st_size} bytes／ページ数 {page_count}／ページサイズ {page_size}／空きページ {free_pages}')
        step = time.monotonic()
        report('DB公開中：配信用DBをコピーしています')
        with connect(database, True) as source, connect(staged) as dest:
            source.backup(dest)
            dest.execute('DROP TABLE IF EXISTS assy_aliases')
            if aliases:
                dest.execute('CREATE TABLE assy_aliases(original_name TEXT PRIMARY KEY, display_name TEXT NOT NULL)')
                dest.executemany('INSERT INTO assy_aliases VALUES(?,?)', aliases.items())
            dest.commit()
        if aliases:
            report(f'ASSY名対応表を配信用DBに登録しました（{len(aliases):,}件）')
        report(f'公開工程完了：コピー {time.monotonic()-step:.3f}秒／配信DB {staged.stat().st_size} bytes')
        step = time.monotonic()
        report('DB公開中：配信用DBの整合性を検証しています')
        validate(staged)
        report(f'公開工程完了：整合性検証 {time.monotonic()-step:.3f}秒')
        step = time.monotonic()
        report('DB公開中：配信用DBのハッシュを計算しています')
        checksum = digest(staged)
        report(f'公開工程完了：ハッシュ計算 {time.monotonic()-step:.3f}秒')
        step = time.monotonic()
        report('DB公開中：最新版情報を公開しています')
        manifest = {'file':name,'sha256':checksum,'size':staged.stat().st_size,
                    'updated':metadata(staged)['updated']}
        commit_publication(folder/'latest.json', manifest, staged, database,
                           save_json=save_json, lock=lock, report=report)
        report(f'公開工程完了：最新版情報 {time.monotonic()-step:.3f}秒／公開合計 {time.monotonic()-started:.3f}秒')
        return manifest
    except Exception:
        staged.unlink(missing_ok=True)
        raise
