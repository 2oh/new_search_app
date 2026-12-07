"""Daily PDF index builder. Run with --config <json>; Python not needed in EXE."""
import argparse
from datetime import datetime
import logging
from pathlib import Path
import sys

from pdf_catalog import ingest, operation_lock, publish
from db_update_config import load

APP_VERSION = 'v1.3.1'


def main(argv=None):
    parser = argparse.ArgumentParser(description='PDF索引を作成して公開します')
    parser.add_argument('--config', type=Path, required=True)
    args = parser.parse_args(argv)
    logger = logging.getLogger('pdf-index')
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    logger.addHandler(logging.StreamHandler(sys.stdout))
    try:
        config_file = args.config.absolute()
        paths = load(config_file, 'pdf_index')
        paths['logs'].mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(paths['logs'] / f'pdf-index-{datetime.now():%Y%m%d}.log', encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        logger.addHandler(handler)
        logger.info('PDF索引更新ツール %s / 設定：%s', APP_VERSION, config_file)
        with operation_lock(paths['database'].with_suffix('.update.lock')):
            logger.info('PDF索引の更新開始')
            ingest(paths['root'], paths['database'], logger.info)
            published = publish(paths['database'], paths['publish'], logger.info)
            logger.info('公開完了：%s', published['file'])
        return 0
    except Exception:
        logger.exception('PDF索引更新・公開に失敗しました。前回の公開版を維持します。')
        return 1
    finally:
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)


if __name__ == '__main__':
    raise SystemExit(main())
