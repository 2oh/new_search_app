"""Build and publish a separate vehicle-specification snapshot."""
import argparse
from datetime import datetime
import json
import logging
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import uuid

from pdf_catalog import connect, digest, operation_lock, save_json
from publish_retention import commit_publication
from specification_catalog import MANIFEST, SOURCE_NAME, build, validate


def publish(database, folder, report=None):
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
                           save_json=save_json, lock=operation_lock, report=report)
    except Exception:
        staged.unlink(missing_ok=True)
        raise
    return target


def main(argv=None):
    parser = argparse.ArgumentParser(description='仕様Excel①から車両仕様DBを作成して公開')
    parser.add_argument('--config', type=Path, required=True)
    args = parser.parse_args(argv)
    logger = logging.Logger('specification-batch', logging.INFO)
    logger.addHandler(logging.StreamHandler(sys.stdout))
    handler = None
    try:
        config_file = args.config.absolute()
        config = json.loads(config_file.read_text(encoding='utf-8-sig'))
        paths = {}
        for key in ('root', 'publish', 'logs'):
            entry = config.get(key)
            if not isinstance(entry, str) or not entry.strip():
                raise ValueError(f'設定に {key} が必要です')
            paths[key] = config_file.parent / entry
        source = paths['root'] / SOURCE_NAME
        logs = paths['logs']
        logs.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(logs / f'specification-{datetime.now():%Y%m%d}.log', encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        logger.addHandler(handler)
        logger.info('仕様Excel①を読み込みます：%s', source)
        warning_count = 0

        def warn(message):
            nonlocal warning_count
            warning_count += 1
            logger.warning('%s', message)

        with operation_lock(paths['publish'] / '.specification-update.lock'), TemporaryDirectory() as temp:
            database = Path(temp) / 'specification.sqlite'
            info = build(source, database, warn)
            target = publish(database, paths['publish'], logger.info)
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
