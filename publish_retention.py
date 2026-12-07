"""Commit a validated SQLite publication and retain recent generations."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import re
import stat
import time


RETENTION_SECONDS = 10 * 24 * 60 * 60
SNAPSHOT_PREFIXES = {
    'pdf-latest.json': 'pdf-catalog',
    'latest.json': 'catalog',
    'spec-latest.json': 'spec-catalog',
}


def _is_regular_file(info):
    return (stat.S_ISREG(info.st_mode)
            and not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _previous_snapshot(manifest_path, pattern):
    try:
        info = manifest_path.lstat()
    except FileNotFoundError:
        return None
    if not _is_regular_file(info):
        raise ValueError('旧公開情報が通常のファイルではありません')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
    name = manifest.get('file') if isinstance(manifest, dict) else None
    if not isinstance(name, str) or not pattern.fullmatch(name):
        raise ValueError('旧公開DBのファイル名が不正です')
    if not _is_regular_file(manifest_path.with_name(name).lstat()):
        raise ValueError('旧公開DBが通常のファイルではありません')
    return name


def _remove_expired(folder, pattern, protected):
    cutoff = time.time() - RETENTION_SECONDS
    expired = []
    for entry in folder.iterdir():
        if not pattern.fullmatch(entry.name) or os.path.normcase(entry.name) in protected:
            continue
        info = entry.lstat()
        if _is_regular_file(info) and info.st_mtime < cutoff:
            expired.append(entry)
    for entry in expired:
        entry.unlink()
    return len(expired)


def commit_publication(manifest_path, manifest, staged, database, *, save_json, lock, report=None,
                       working_update=nullcontext):
    """Switch the family manifest under lock and clean up after the switch."""
    def notify(message):
        if report is not None:
            try:
                report(message)
            except Exception:
                pass  # Diagnostics cannot invalidate a committed publication.

    manifest_path = Path(manifest_path)
    prefix = SNAPSHOT_PREFIXES[manifest_path.name]
    pattern = re.compile(rf'{prefix}-[0-9a-f]{{32}}\.sqlite')
    current = manifest['file']
    if not pattern.fullmatch(current):
        raise ValueError('公開DBのファイル名が不正です')

    committed = False
    try:
        with lock(manifest_path.with_suffix('.publish.lock')):
            previous = None
            inspection_error = None
            try:
                previous = _previous_snapshot(manifest_path, pattern)
            except (OSError, ValueError) as exc:
                inspection_error = exc

            with working_update():
                target = staged.rename(manifest_path.with_name(current))
                try:
                    save_json(manifest_path, manifest)
                except Exception as write_error:
                    # A failed network response can leave the state of the manifest uncertain.
                    try:
                        observed = _previous_snapshot(manifest_path, pattern)
                        if observed != current:
                            target.unlink()
                    except (OSError, ValueError):
                        raise write_error
                    if observed != current:
                        raise
                    committed = True
                    notify(f'最新版情報の書き込みで異常が発生しました。公開を確認し、整理を見送りました：{write_error}')
                    return
                committed = True

            if inspection_error is not None:
                notify(f'公開DBの整理を見送りました（直前版を確認できません）：{inspection_error}')
            elif previous is not None:
                protected = {os.path.normcase(name) for name in (current, previous, Path(database).name)}
                removed = _remove_expired(manifest_path.parent, pattern, protected)
                if removed:
                    notify(f'保管期限を過ぎた公開DBを削除しました：{removed}件')
    except Exception as exc:
        if not committed:
            raise
        notify(f'公開DBの整理を完了できませんでした：{exc}')
