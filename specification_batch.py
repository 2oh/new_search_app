"""Build and publish a separate vehicle-specification snapshot."""
import argparse
from contextlib import contextmanager, nullcontext
from datetime import datetime
import logging
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
import uuid

from db_update_config import load
from pdf_catalog import connect, digest, operation_lock, save_json
from publish_retention import SNAPSHOT_PREFIXES, commit_publication
from specification_catalog import MANIFEST, SOURCE_NAME, build, validate


def publish(database, folder, report=None, *, working_update=nullcontext):
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f'spec-catalog-{uuid.uuid4().hex}.sqlite'
    staged = target.with_name(f'.{target.name}')
    try:
        with connect(database, True) as source, connect(staged) as destination:
            source.backup(destination)
        info = validate(staged)
        manifest = dict(file=target.name, sha256=digest(staged),
                        size=staged.stat().st_size, updated=info['updated'])
        commit_publication(folder / MANIFEST, manifest, staged, database,
                           save_json=save_json, lock=operation_lock, report=report,
                           working_update=working_update)
    except Exception:
        staged.unlink(missing_ok=True)
        raise
    return target


@contextmanager
def replace_work_database(staged, database, report):
    previous = staged.with_suffix('.previous')
    had_database = database.exists()
    restore_failed = False
    try:
        if had_database:
            shutil.copy2(database, previous)
        staged.replace(database)
        try:
            yield
        except BaseException:
            try:
                if had_database:
                    previous.replace(database)
                else:
                    database.unlink()
            except OSError as error:
                restore_failed = True
                raise RuntimeError(f'作業DBを元に戻せません。旧DB（存在した場合）：{previous}') from error
            raise
    finally:
        # Preserve the backup if restoring the previous work DB failed.
        if not restore_failed:
            try:
                previous.unlink(missing_ok=True)
            except OSError as error:
                report(f'旧作業DBの一時コピーを削除できませんでした：{error}')


def rebuild(source, folder, database, warn, report):
    if database is None:
        with TemporaryDirectory() as temp:
            staged = Path(temp) / 'specification.sqlite'
            info = build(source, staged, warn)
            return info, publish(staged, folder, report)

    if database.is_symlink():
        raise ValueError(f'仕様作業DBは通常のファイルを指定してください：{database}')
    database = database.resolve()
    if database.parent == folder.resolve() and any(
        re.fullmatch(rf'{prefix}-[0-9a-f]{{32}}\.sqlite', database.name, re.IGNORECASE)
        for prefix in SNAPSHOT_PREFIXES.values()
    ):
        raise ValueError(f'公開DBのファイル名は仕様作業DBに指定できません：{database}')
    database.parent.mkdir(parents=True, exist_ok=True)
    with operation_lock(database.with_name(f'{database.name}.update.lock')):
        if database.exists():
            validate(database)
        staged = database.with_name(f'.spec-build-{uuid.uuid4().hex}.sqlite')
        try:
            info = build(source, staged, warn)
            target = publish(staged, folder, report,
                             working_update=lambda: replace_work_database(staged, database, report))
            return info, target
        finally:
            staged.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description='仕様Excel①から車両仕様DBを作成して公開')
    parser.add_argument('--config', type=Path, required=True)
    args = parser.parse_args(argv)
    logger = logging.Logger('specification-batch', logging.INFO)
    logger.addHandler(logging.StreamHandler(sys.stdout))
    handler = None
    try:
        config_file = args.config.absolute()
        paths = load(config_file, 'specification')
        source = paths['root'] / SOURCE_NAME
        logs = paths['logs']
        logs.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(logs / f'specification-{datetime.now():%Y%m%d}.log', encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        logger.addHandler(handler)
        logger.info('設定：%s / 作業DB：%s', config_file, paths.get('database', '一時フォルダ'))
        logger.info('仕様Excel①を読み込みます：%s', source)
        warning_count = 0

        def warn(message):
            nonlocal warning_count
            warning_count += 1
            logger.warning('%s', message)

        with operation_lock(paths['publish'] / '.specification-update.lock'):
            info, target = rebuild(source, paths['publish'], paths.get('database'), warn, logger.info)
        logger.info('公開完了：%s / 車番 %s 件 / 警告 %d 件', target.name, info['count'], warning_count)
        return 0
    except Exception:
        logger.exception('仕様データの更新・公開に失敗しました。前回の公開版を維持します。')
        return 1
    finally:
        if handler is not None:
            handler.close()


if __name__ == '__main__':
    raise SystemExit(main())
