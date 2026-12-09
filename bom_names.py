"""Assemble searchable BOM names from the original Excel rows and heading styles."""
import pandas as pd


def _text(value):
    if pd.isna(value):
        return ''
    value = str(value).strip()
    return '' if value.lower() in ('nan', 'none') else value


def assemble_names(frame, columns, name_indices, worksheet, header):
    primary, *details = name_indices
    id_columns = [columns[key] for key in ('品番', 'PG名', '数量') if key in columns]
    # Stream font metadata once, including in pandas' read-only workbook.
    styles = (worksheet.iter_rows(min_row=header + 2, max_row=header + len(frame) + 1,
                                  min_col=primary + 1, max_col=primary + 1)
              if hasattr(worksheet, 'iter_rows') and len(frame) else ())
    parent = ''
    heading = ''
    names = []
    for row in frame.itertuples(index=False, name=None):
        cell = next(styles, ()) if styles else ()
        major = _text(row[primary])
        detail = ' '.join(filter(None, (_text(row[i]) for i in details)))
        if not major and not detail:
            if heading:
                parent = ''
            heading = ''
            names.append('')
            continue
        enclosed = (major.startswith('(') and major.endswith(')') or
                    major.startswith('（') and major.endswith('）'))
        bold = bool(cell and getattr(getattr(cell[0], 'font', None), 'bold', False))
        if major and not detail and (enclosed or bold) and not any(_text(row[i]) for i in id_columns):
            heading = parent = major
            names.append(major)
            continue
        if major:
            parent = major
        parts = [major or (parent if detail else ''), detail]
        if heading and parts[0] != heading:
            parts.insert(0, heading)
        names.append('\n'.join(filter(None, parts)))
    return names
