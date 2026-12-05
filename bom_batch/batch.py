"""Run on the indexing Windows PC, manually or by Task Scheduler."""
import argparse
from datetime import datetime
import json
import logging
from pathlib import Path
import threading
import time
import sys
from .catalog import ingest
from .storage import lock, publish
from .assy_names import INVENTORY_FILENAME, write_sheet_inventory


def main():
    # Match the UTF-8 command wrappers even when output is redirected to a pipe.
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,'reconfigure'):
            stream.reconfigure(encoding='utf-8',errors='backslashreplace')
    parser = argparse.ArgumentParser(description='構成部品表検索 初回／日次取込')
    parser.add_argument('--config', default='batch_config.json')
    parser.add_argument('--full', action='store_true')
    parser.add_argument('--verbose', action='store_true',help='シート別の詳細ログも出力')
    args = parser.parse_args()
    started = time.monotonic()
    logger = logging.getLogger('parts_batch')
    logger.setLevel(logging.INFO)
    logger.propagate = False
    formatter = logging.Formatter('%(asctime)s %(message)s')
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    logger.addHandler(console)
    stopped = threading.Event()
    status = ['設定を読み込んでいます']
    thread = None
    def report(message):
        status[0] = str(message)
        logger.info(message)
    report.status = lambda message: status.__setitem__(0,str(message))
    report.detail = report if args.verbose else lambda message: None
    def heartbeat():
        while not stopped.wait(5):
            logger.info('処理中… 経過 %.0f秒 ／ %s',time.monotonic()-started,status[0])
    try:
        config_path = Path(args.config).resolve()
        report(f'構成部品表DBバッチ開始：設定 {config_path}／取込方式 {"全件" if args.full else "差分"}')
        cfg = json.loads(config_path.read_text(encoding='utf-8-sig'))
        def resolve(key):
            p = Path(cfg[key])
            return p if p.is_absolute() else config_path.parent/p
        log_dir = resolve('logs')
        log_dir.mkdir(parents=True,exist_ok=True)
        logfile = log_dir/f'batch-{datetime.now():%Y%m%d-%H%M%S-%f}.log'
        handler = logging.FileHandler(logfile,encoding='utf-8')
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        # Keep openpyxl warnings in the same file and console as batch progress.
        logging.captureWarnings(True)
        warning_logger = logging.getLogger('py.warnings')
        warning_logger.addHandler(handler)
        warning_logger.addHandler(console)
        report(f'ログ保存先：{logfile}')
        thread = threading.Thread(target=heartbeat,daemon=True)
        thread.start()
        db = resolve('database')
        publish_folder = resolve('publish')
        with lock(str(db)+'.lock'):
            stats = ingest(resolve('root'),db,
                           [str((config_path.parent/Path(p)).resolve()) for p in cfg.get('exclude',[])],
                           args.full,report)
            report('DB公開中：クライアント向けデータを作成しています')
            publication = publish(db,publish_folder,report=report)
            inventory = publish_folder/INVENTORY_FILENAME
            try:
                write_sheet_inventory(db, inventory)
                report(f'ASSY名一覧を出力しました。{inventory}')
            except Exception:
                logger.exception('ASSY名一覧を出力できませんでした。DBの公開は完了しています（%s）', inventory)
        report(f"正常終了：対象 {stats['files']}件／取込 {stats['updated']}件／変更なし {stats['unchanged']}件／削除・対象外化 {stats['deleted']}件／xls除外 {stats['skipped']}件／経過 {time.monotonic()-started:.1f}秒")
        logger.info('公開=%s',publication['file'])
        return 0
    except (Exception,KeyboardInterrupt):
        logger.exception('更新失敗・中断。公開済みDBは維持されます')
        return 1
    finally:
        logging.captureWarnings(False)
        for warning_handler in list(logging.getLogger('py.warnings').handlers):
            if warning_handler in logger.handlers:
                logging.getLogger('py.warnings').removeHandler(warning_handler)
        stopped.set()
        if thread:
            thread.join(timeout=2)
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()


if __name__ == '__main__':
    raise SystemExit(main())
