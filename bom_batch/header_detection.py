"""Identify the actual table header, independent of column A and title rows."""
import re
import unicodedata


def label(value):
    text = unicodedata.normalize('NFKC', str(value or '')).casefold()
    return re.sub(r'\s+', '', text)


def find_header(raw):
    for index,row in raw.iterrows():
        names = [label(value) for value in row]
        # Whole labels, not substrings of a title or note such as 品名と数量の説明.
        if '品名' in names and '数量' in names:
            columns = {name:names.index(label(name)) for name in
                       ('品番','PG名','品名','材料','数量') if label(name) in names}
            # App A also accepts PG, P.G. and full-width/spacing variants.
            if 'PG名' not in columns:
                for i, value in enumerate(names):
                    compact = re.sub(r'[./／・_\-]', '', value)
                    if compact.startswith('pg'):
                        columns['PG名'] = i
                        break
            return int(index), columns
    return None, {}
