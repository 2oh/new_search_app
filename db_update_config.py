"""Read consolidated and standalone database updater settings."""
import json
from pathlib import Path


CONFIG_NAME = 'db_update_config.json'
JOBS = ('pdf_index', 'bom', 'specification')


def load(path, job):
    path = Path(path).absolute()
    config = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(config, dict):
        raise ValueError('設定にはJSONオブジェクトが必要です')
    combined = path.name.lower() == CONFIG_NAME or any(name in config for name in JOBS)
    fields = config.get(job) if combined else config
    if not isinstance(fields, dict):
        raise ValueError(f'設定に {job} が必要です')

    def resolve(value, key):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f'設定に {key} が必要です')
        return path.parent / value

    paths = {key: resolve(config.get(key), key) for key in ('publish', 'logs')}
    paths['root'] = resolve(fields.get('root'), f'{job}.root' if combined else 'root')
    if combined or job != 'specification' or 'database' in fields:
        paths['database'] = resolve(fields.get('database'), f'{job}.database' if combined else 'database')
        if job != 'bom' and paths['database'].suffix.lower() not in ('.sqlite', '.db'):
            raise ValueError('databaseはDBファイル名まで指定してください')

    if combined:
        database = paths['database'].resolve()
        for other in JOBS:
            if other == job:
                continue
            other_fields = config.get(other)
            other_database = other_fields.get('database') if isinstance(other_fields, dict) else None
            if isinstance(other_database, str) and other_database.strip():
                try:
                    other_path = (path.parent / other_database).resolve()
                    same_database = database == other_path or database.samefile(other_path)
                except (OSError, ValueError):
                    # An unavailable or malformed path is handled by its own updater.
                    continue
                if same_database:
                    raise ValueError(f'{job}と{other}で同じ作業DBが設定されています：{database}')

    if job == 'bom':
        excludes = fields.get('exclude', [])
        if not isinstance(excludes, list):
            raise ValueError('excludeには除外するフォルダの配列を指定してください')
        paths['exclude'] = [str(resolve(value, 'exclude').resolve()) for value in excludes]
    return paths
