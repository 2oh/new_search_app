"""ASSY name settings and a read-only inventory of indexed sheets."""
import csv
import os
from pathlib import Path
import tempfile

from openpyxl import Workbook

from .catalog import connect


MAP_FILENAME = 'assy_name_map.csv'
INVENTORY_FILENAME = 'ASSY名一覧.xlsx'
MAP_HEADER = ['元シート名', '統一ASSY名']


def read_assy_name_map(path):
    try:
        stream = path.open(encoding='utf-8-sig', newline='')
    except FileNotFoundError:
        return {}

    with stream:
        reader = csv.reader(stream, strict=True)
        names = {}
        originals = set()
        try:
            if next(reader, None) != MAP_HEADER:
                raise ValueError('先頭行に「元シート名,統一ASSY名」が必要です')
            for row in reader:
                if not any(cell.strip() for cell in row):
                    continue
                if len(row) != 2 or not row[0].strip() or any('\0' in cell for cell in row):
                    raise ValueError('元シート名と統一ASSY名の2列を指定してください')
                original, display = row
                if original in originals:
                    raise ValueError(f'元シート名が重複しています（{original}）')
                originals.add(original)
                if display.strip():
                    names[original] = display
        except (ValueError, csv.Error) as exc:
            raise ValueError(f'{path.name} の {max(reader.line_num, 1)} 行目を確認してください。{exc}') from exc
    return names


def write_sheet_inventory(database, path):
    with connect(database, True) as db:
        names = db.execute('SELECT name, COUNT(*) FROM sheets GROUP BY name ORDER BY name').fetchall()

    path = Path(path)
    workbook = Workbook()
    temporary = None
    try:
        sheet = workbook.active
        sheet.title = 'ASSY名一覧'
        sheet.append(['元シート名', 'シート数'])
        for name, count in names:
            sheet.append([name, count])
            # Excel sheet names can start with "=" or resemble Excel error literals.
            sheet.cell(sheet.max_row, 1).data_type = 's'
        sheet.freeze_panes = 'A2'
        sheet.column_dimensions['A'].width = 42
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.xlsx', delete=False) as stream:
            temporary = Path(stream.name)
        workbook.save(temporary)
        os.replace(temporary, path)
    finally:
        workbook.close()
        if temporary is not None:
            temporary.unlink(missing_ok=True)
