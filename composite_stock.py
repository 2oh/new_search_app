"""Part stock snapshots are independent of distributed databases and PDF stock."""
from copy import deepcopy
import json
from pathlib import Path

from normal_search import path_key
from part_rules import compact_material, display_material, fullwidth_part_name, normalize_identifier, part_key, pdf_keyword
from pdf_catalog import save_json


def validate(items):
    if not isinstance(items, list):
        raise ValueError('部品ストックの形式が不正です')
    seen = set()
    for item in items:
        if (not isinstance(item, dict) or any(not isinstance(item.get(k), str) for k in
                ('key', 'name', 'identifier', 'material', 'keyword', 'pdf_status'))
                or type(item.get('selected')) is not bool
                or not isinstance(item.get('pdfs'), list) or not isinstance(item.get('occurrences'), list)):
            raise ValueError('部品ストックの項目が不正です')
        if item['key'] in seen:
            raise ValueError('部品ストックに重複があります')
        seen.add(item['key'])
        for path in item['pdfs']:
            if not isinstance(path, str) or not Path(path).is_absolute() or Path(path).suffix.lower() != '.pdf':
                raise ValueError('部品ストックのPDFパスが不正です')
        for occurrence in item['occurrences']:
            if (not isinstance(occurrence, dict) or any(not isinstance(occurrence.get(k), str) for k in
                    ('path', 'sheet', 'product_id', 'name')) or not Path(occurrence['path']).is_absolute()
                    or type(occurrence.get('row')) is not int):
                raise ValueError('部品ストックの使用ASSYが不正です')
    return items


def load(path):
    if not Path(path).exists():
        return []
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('version') != 1:
        raise ValueError('部品ストックのバージョンが不正です')
    by_key = {}
    for item in validate(data.get('items')):
        item['name'] = fullwidth_part_name(item['name'])
        for occurrence in item['occurrences']:
            occurrence['name'] = fullwidth_part_name(occurrence['name'])
        item['material'] = display_material(compact_material(item['material']))
        identifier = normalize_identifier(item['identifier'])
        if identifier:
            item['identifier'] = identifier
            item['keyword'] = pdf_keyword(identifier)
            item['key'] = part_key(identifier, item['material'])
        existing = by_key.setdefault(item['key'], item)
        if existing is not item:
            existing['selected'] = existing['selected'] or item['selected']
            merge_references(existing, item)
    return list(by_key.values())


def save(path, items):
    save_json(path, {'version': 1, 'items': validate(items)})


def merge_references(item, group):
    for occurrence in group['occurrences']:
        # Older stock entries lack mtime. Adding the same source again
        # fills in its snapshot date and folder without creating a duplicate.
        metadata = ('mtime', 'folder')
        identity = {k:v for k,v in occurrence.items() if k not in metadata}
        existing = next((o for o in item['occurrences']
            if {k:v for k,v in o.items() if k not in metadata} == identity), None)
        if existing is None:
            item['occurrences'].append(deepcopy(occurrence))
        else:
            existing.update({key: occurrence[key] for key in metadata if key in occurrence})
    paths = {path_key(p) for p in item['pdfs']}
    for path in group['pdfs']:
        if path_key(path) not in paths:
            item['pdfs'].append(path)
            paths.add(path_key(path))
    if item['pdfs']:
        item['pdf_status'] = f"{len(item['pdfs'])}件"


def add(items, groups):
    result = deepcopy(items)
    by_key = {item['key']: item for item in result}
    for group in groups:
        if group['key'] not in by_key:
            item = deepcopy(group)
            item['selected'] = True
            result.append(item)
            by_key[item['key']] = item
        else:
            item = by_key[group['key']]
            item['name'], item['selected'] = group['name'], True
            item['pdf_status'] = group['pdf_status']
            merge_references(item, group)
    return validate(result)
