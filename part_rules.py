"""Part identity and eligibility rules."""
import json
import re
import string
import unicodedata

import pandas as pd

DEFAULT_RULES = ({'match_type': 'startswith', 'value': '16'},)
ASCII_ALNUM = string.ascii_letters + string.digits
FULLWIDTH_ALNUM = str.maketrans(''.join(chr(ord(char) + 0xFEE0) for char in ASCII_ALNUM), ASCII_ALNUM)
PART_NAME_WIDTH = {code: code + 0xFEE0 for code in range(0x21, 0x7F)}
PART_NAME_WIDTH.update(str.maketrans(' ¢£¬¯¦¥₩', '　￠￡￢￣￤￥￦'))
HALFWIDTH_KANA = re.compile(r'[\u3041-\u30FA]?[\uFF61-\uFF9F][\uFF61-\uFF9F\u3099\u309A]*')
DOMEX = re.compile('DOMEX|ＤＯＭＥＸ', re.IGNORECASE)


def fullwidth_part_name(name: str) -> str:
    # Normalize kana in runs so that a letter and its voicing mark compose together.
    kana = HALFWIDTH_KANA.sub(lambda match: unicodedata.normalize('NFKC', match[0]), name)
    return kana.translate(PART_NAME_WIDTH)


def rename_material(value):
    return DOMEX.sub('STRENX', value) if isinstance(value, str) else value


def compact_material(value):
    return rename_material(''.join(str(value or '').split()).translate(FULLWIDTH_ALNUM))


def display_material(compact):
    return compact.replace('t', ' t').replace('φ', ' φ')


def space_after_thickness(material):
    # The 2B finish starts with a digit, so identify it before reading a
    # compacted value as a thickness followed by a letter.
    material = re.sub(r'(t[0-9]+(?:[.,][0-9]+)?)\s*(2)\s*([Bb])(?![A-Za-z0-9])',
                      r'\1 \2\3', material)
    return re.sub(r'(t[0-9]+(?:[.,][0-9]+)?)(?=[^0-9.,\s])', r'\1 ', material)


def part_key(identifier, material, *source):
    identity = [identifier, material]
    if not identifier:
        identity.extend(source)
    return json.dumps(identity, ensure_ascii=False)


def clean(value):
    if value is None or pd.isna(value):
        return ''
    text = str(value).strip()
    return '' if text.lower() in ('nan', 'none') else text


def normalize_identifier(value):
    """Preserve the BOM identifier's punctuation and leading zeroes."""
    return ''.join(clean(value).split()).translate(FULLWIDTH_ALNUM)


def pdf_keyword(value):
    """Build a drawing lookup keyword from the BOM identifier."""
    text = normalize_identifier(value)
    match = re.search(r'[A-Za-z0-9]', text)
    if not match:
        return ''
    text = text[match.start():]
    if len(text) > 1 and text[0].upper() in 'IUHF' and text[1].isdigit():
        text = text[1:]
    for pattern in ('R/L', 'L/R', 'A/B', '/'):
        text = text.split(pattern, 1)[0]
    return text


def is_zero_quantity(value):
    text = clean(value)
    if not text:
        return False
    try:
        return float(text.replace(',', '')) == 0.0
    except ValueError:
        return False


def eligible(number, raw_pg, resolved_pg, quantity, color, rules=DEFAULT_RULES):
    number, resolved_pg = map(normalize_identifier, (number, resolved_pg))
    if is_zero_quantity(quantity) or clean(color) or not (number or resolved_pg):
        return False
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        value = normalize_identifier(rule.get('value'))
        if value and str(rule.get('match_type', '')).strip().lower() == 'startswith':
            if number.startswith(value) or resolved_pg.startswith(value):
                return False
    return True
