"""App A v1.2.1 extraction functions, unchanged except module isolation.
Source SHA256: 04aac94cd795b728fdcbca20caf0e7fd315977d602d0d7fae8e251cf937e5173
"""
import re
import pandas as pd
from openpyxl import load_workbook
def debug_print(*args, **kwargs):
    pass

def normalize(text: str) -> str:
    if text is None:
        return ""
    s = str(text).strip().lower()
    s = s.translate(str.maketrans(
        "０１２３４５６７８９ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ",
        "0123456789abcdefghijklmnopqrstuvwxyz"
    ))
    s = re.sub(r"[／/⁄・\.\s　\-＿_]", "", s)
    return s

def detect_columns(file_path: str, sheet_name: str, header_row_index: int, target_columns=None):
    if target_columns is None:
        target_columns = ["品番", "PG名", "品名", "材料", "数量"]

    df = pd.read_excel(file_path, sheet_name=sheet_name, header=header_row_index)

    debug_print(f"\n[DEBUG] ===== detect_columns start =====")
    debug_print(f"[DEBUG] header_row_index = {header_row_index}")
    debug_print(f"[DEBUG] df.columns = {list(df.columns)}")

    detected = {}
    normalized_cols = [normalize(c) for c in df.columns]
    debug_print(f"[DEBUG] normalized_cols = {normalized_cols}")

    for target in target_columns:
        norm_target = normalize(target)
        debug_print(f"[DEBUG] Searching for '{target}' (normalized='{norm_target}')")
        for i, col in enumerate(normalized_cols):
            if norm_target in col or col in norm_target:
                debug_print(f"[DEBUG]  -> matched '{df.columns[i]}' (normalized='{col}')")
                detected[target] = i
                break
            if norm_target.startswith("pg") and ("pg" in col or "ｐｇ" in col):
                debug_print(f"[DEBUG]  -> matched (special rule) '{df.columns[i]}' (normalized='{col}')")
                detected[target] = i
                break
    debug_print(f"[DEBUG] detect_columns detected={detected}")
    debug_print(f"[DEBUG] ===== detect_columns end =====\n")

    return detected

def get_white_theme_indices(workbook) -> set[int]:
    """Resolve white theme entries by name (SpreadsheetML uses light/dark order)."""
    from xml.etree import ElementTree as ET

    if not workbook.loaded_theme:
        return set()
    try:
        theme = ET.fromstring(workbook.loaded_theme)
    except (ET.ParseError, ValueError, TypeError):
        return set()
    ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    scheme = theme.find(f".//{ns}clrScheme")
    if scheme is None:
        return set()
    names = ("lt1", "dk1", "lt2", "dk2", "accent1", "accent2",
             "accent3", "accent4", "accent5", "accent6", "hlink", "folHlink")
    white = set()
    for index, name in enumerate(names):
        entry = scheme.find(ns + name)
        if entry is None or len(entry) == 0:
            continue
        color = entry[0]
        if color.tag == ns + "srgbClr":
            rgb = color.get("val", "")
        elif color.tag == ns + "sysClr":
            rgb = color.get("lastClr", "")
        else:
            continue
        if rgb.upper() == "FFFFFF":
            white.add(index)
    return white

def get_quantity_colors(file_path: str, sheet_name: str, header_row_index: int, quantity_col_index: int, *, workbook=None):
    """
    数量セルに「何らかの色が付いているかどうか」を判定して返す。
    - パターンなし or 塗りなし → ""（無色扱い）
    - 何らかの色（RGB / indexed / theme） → 何かしらの文字列（非空）
    """
    wb = workbook if workbook is not None else load_workbook(file_path, data_only=True)

    try:
        ws = wb[sheet_name]
        colors = []
        white_theme_indices = get_white_theme_indices(wb)
        quantity_column = quantity_col_index + 1  # openpyxlは1始まり
        first_data_row = header_row_index + 2
        merged_quantity_cells = {}
        # 数量列を含む結合範囲では、各行の色を結合元（左上）から取得する。
        # 他列だけの結合や、結合されていない数量セルには影響させない。
        for merged_range in ws.merged_cells.ranges:
            if merged_range.min_col <= quantity_column <= merged_range.max_col:
                anchor = ws.cell(merged_range.min_row, merged_range.min_col)
                for row_idx in range(max(first_data_row, merged_range.min_row), merged_range.max_row + 1):
                    merged_quantity_cells[row_idx] = anchor

        for row_idx in range(first_data_row, ws.max_row + 1):
            cell = merged_quantity_cells.get(row_idx)
            if cell is None:
                cell = ws.cell(row=row_idx, column=quantity_column)
            fill = cell.fill

            if not fill:
                colors.append("")
                continue

            pattern = getattr(fill, "patternType", None)

            # パターンが none / 未設定なら「塗りなし」とみなす
            if pattern in (None, "none"):
                colors.append("")
                continue

            fg = fill.fgColor
            if fg is None:
                colors.append("")
                continue

            colored = False
            marker = ""

            # 1) RGB 色
            if fg.type == "rgb":
                # 完全な白 or 透明っぽい値は「塗りなし」とみなす
                if fg.rgb not in (None, "00000000", "FFFFFFFF"):
                    colored = True
                    marker = fg.rgb

            # 2) インデックス色（パレット）
            elif fg.type == "indexed":
                try:
                    index = fg.indexed

                    # ブック独自のカラーパレットがあればそれを優先
                    indexed_colors = getattr(wb, "_colors", None)

                    if indexed_colors and 0 <= index < len(indexed_colors):
                        rgb = indexed_colors[index]
                    else:
                        from openpyxl.styles.colors import COLOR_INDEX
                        rgb = COLOR_INDEX[index]

                    # ARGB/RGBどちらでも下6桁で判定
                    rgb6 = str(rgb)[-6:].upper()

                    # 白だけ「色なし」扱い
                    if rgb6 != "FFFFFF":
                        colored = True
                        marker = f"indexed:{index} ({rgb})"

                except (IndexError, TypeError, ValueError):
                    # 色を解決できない場合は、安全側で「色あり」
                    colored = True
                    marker = f"indexed:{fg.indexed}"

            # 3) テーマ色
            elif fg.type == "theme":
                # 白を暗くした色（薄いグレーを含む）は色あり。
                # 白以外を明るくしても、完全な白（tint=1）以外は色あり。
                # 解決できないテーマ色も、安全側で色ありを維持する。
                is_white = (
                    fg.tint == 1.0
                    or (fg.theme in white_theme_indices and fg.tint >= 0.0)
                )
                colored = not is_white
                marker = f"theme:{fg.theme}"

            # その他タイプは一応「色なし」として扱う
            if colored:
                colors.append(marker)
            else:
                colors.append("")

        return colors

    finally:
        if workbook is None:
            wb.close()

def extract_data_from_excel(file_path: str, sheet_name: str, detected_columns: dict, header_row_index: int):
    df = pd.read_excel(file_path, sheet_name=sheet_name, header=header_row_index)

    col_items = []
    for key in ["品番", "PG名", "品名", "材料", "数量"]:
        if key in detected_columns:
            col_name = df.columns[detected_columns[key]]
            col_items.append(col_name)

    sub_df = df[col_items].copy() if col_items else pd.DataFrame()

    # --- 品名列が結合されている場合への対応 ---
    cols = list(df.columns)

    # --- 共通列への対応 ---
    # 「共通」は内部処理には使わず、検索結果テーブルに表示するだけの項目。
    # Excel上に「共通」を含む列があれば取得する。
    common_col = next((c for c in df.columns if "共通" in str(c)), None)

    if common_col:
        sub_df["共通"] = (
            df[common_col]
            .fillna("")
            .astype(str)
            .str.strip()
            .replace({"nan": "", "None": "", "none": ""})
        )

    def find_name_block_indices(cols):
        for i, c in enumerate(cols):
            if "品名" in str(c):
                j = i + 1
                block = [i]
                while j < len(cols):
                    cj = str(cols[j])
                    if cj.startswith("Unnamed") or cj.strip() == "" or cj.lower() in ("none", "nan"):
                        block.append(j)
                        j += 1
                    else:
                        break
                return block
        return []

    name_idx = find_name_block_indices(cols)
    if name_idx:
        def clean_name_value(value) -> str:
            if pd.isna(value):
                return ""

            s = str(value).strip()

            if s == "" or s.lower() in ("nan", "none"):
                return ""

            return s

        def join_name_parts(parts: list[str]) -> str:
            return " ".join(p for p in parts if p).strip()

        # 品名列が1列だけの場合は、今まで通りその列の値を品名にする
        if len(name_idx) == 1:
            first_col = df.columns[name_idx[0]]
            sub_df["品名"] = df[first_col].apply(clean_name_value)

        # 品名列が2列以上ある場合は、
        # 1列目を「大品名」としてWK保持し、2列目以降のみの行に引き継ぐ
        else:
            first_name_col = df.columns[name_idx[0]]
            detail_name_cols = [df.columns[i] for i in name_idx[1:]]

            current_major_name = ""
            item_names = []

            for idx, row in df.iterrows():
                major_name = clean_name_value(row.get(first_name_col, ""))
                detail_parts = [
                    clean_name_value(row.get(col, ""))
                    for col in detail_name_cols
                ]
                detail_name = join_name_parts(detail_parts)

                # 品名1列目に値があれば、数量の有無に関係なくWK大品名を更新する
                if major_name:
                    current_major_name = major_name

                if major_name and detail_name:
                    # 同じ行に1列目・2列目両方がある場合は2段表示にする
                    item_name = "\n".join([major_name, detail_name])

                elif major_name:
                    # 1列目のみの通常行
                    item_name = major_name

                elif detail_name:
                    # 2列目以降のみの行は、直近の大品名を前に付けて2段表示にする
                    if current_major_name:
                        item_name = "\n".join([current_major_name, detail_name])
                    else:
                        item_name = detail_name

                else:
                    item_name = ""

                item_names.append(item_name)

            sub_df["品名"] = item_names

    else:
        name_like_cols = [c for c in df.columns if "品名" in str(c)]
        if len(name_like_cols) == 1:
            sub_df["品名"] = (
                df[name_like_cols[0]]
                .apply(lambda v: "" if pd.isna(v) else str(v).strip())
                .replace({"nan": "", "None": "", "none": ""})
            )

    # --- 数量フィルタ ---
    # detect_columns() で検出した数量列を使う。
    # 数量欄が完全に空（NaN / 空白）の行だけ除外し、0 は残す。
    quantity_col = None
    if "数量" in detected_columns:
        quantity_col = df.columns[detected_columns["数量"]]

    # --- PG名のみの行への前行情報引き継ぎ ---
    # Excel上で品名・材料・品番・数量・共通などが縦結合され、
    # 2行目にPG名だけが入っているケースに対応する。
    #
    # 数量が空白でもPG名がある行は、直前行の情報を引き継いで
    # 抽出対象として残す。
    def is_blank_cell_value(value) -> bool:
        if pd.isna(value):
            return True

        s = str(value).strip()

        return s == "" or s.lower() in ("nan", "none")

    pg_col = None
    if "PG名" in detected_columns:
        pg_col = df.columns[detected_columns["PG名"]]

    def fill_from_previous_row_if_blank(target_col: str, idx, prev_idx):
        """
        target_col が sub_df に存在し、現在行が空白なら前行の値を引き継ぐ。
        """
        if target_col not in sub_df.columns:
            return

        current_value = sub_df.at[idx, target_col]
        previous_value = sub_df.at[prev_idx, target_col]

        if is_blank_cell_value(current_value) and not is_blank_cell_value(previous_value):
            sub_df.at[idx, target_col] = previous_value

    if quantity_col is not None and pg_col is not None:
        for pos, idx in enumerate(sub_df.index):
            if pos == 0:
                continue

            prev_idx = sub_df.index[pos - 1]

            quantity_blank = is_blank_cell_value(df.at[idx, quantity_col])
            pg_exists = not is_blank_cell_value(df.at[idx, pg_col])

            if quantity_blank and pg_exists:
                # 品名・材料・品番・共通は、現在行が空白なら前行から補完する
                for target_col in ["品名", "材料", "品番", "共通"]:
                    fill_from_previous_row_if_blank(target_col, idx, prev_idx)

                # 数量は、この行を抽出対象として残すために前行から補完する
                if "数量" in sub_df.columns:
                    previous_quantity = sub_df.at[prev_idx, "数量"]

                    if not is_blank_cell_value(previous_quantity):
                        sub_df.at[idx, "数量"] = previous_quantity

    if quantity_col is not None:
        def keep_row_by_quantity(value):
            if pd.isna(value):
                return False

            s = str(value).strip()

            if s == "" or s.lower() in ("nan", "none"):
                return False

            return True

        # 前行補完後の sub_df["数量"] を見てフィルタする。
        # これにより、Excel上の数量欄が空白でも、PG名ありで前行数量を引き継いだ行は残る。
        if "数量" in sub_df.columns:
            sub_df = sub_df[sub_df["数量"].apply(keep_row_by_quantity)]
        else:
            sub_df = sub_df[df[quantity_col].apply(keep_row_by_quantity)]

    # ✅ 検出された列に基づいて、列名を統一（英字ブレ対応）
    rename_map = {}
    if "品番" in detected_columns:
        rename_map[df.columns[detected_columns["品番"]]] = "品番"
    if "PG名" in detected_columns:
        rename_map[df.columns[detected_columns["PG名"]]] = "PG名"
    if "品名" in detected_columns:
        rename_map[df.columns[detected_columns["品名"]]] = "品名"
    if "材料" in detected_columns:
        rename_map[df.columns[detected_columns["材料"]]] = "材料"
    if "数量" in detected_columns:
        rename_map[df.columns[detected_columns["数量"]]] = "数量"

    sub_df.rename(columns=rename_map, inplace=True)

    # ✅ 品名列が複数（例：'品名', 'Unnamed:3'）ある場合は結合して1列に統一
    name_like_cols = [c for c in sub_df.columns if "品名" in str(c) or "Unnamed" in str(c)]
    if len(name_like_cols) > 1:
        sub_df["品名"] = sub_df[name_like_cols].astype(str).apply(
            lambda row: " ".join(v.strip() for v in row if v.strip() and v.lower() != "nan"),
            axis=1
        )
        sub_df.drop(columns=[c for c in name_like_cols if c != "品名"], inplace=True)

    # ✅ 対象列のみを保持（項番・備考など除外）
    keep_cols = [c for c in ["品番", "PG名", "品名", "材料", "共通", "数量"] if c in sub_df.columns]
    sub_df = sub_df[keep_cols]

    return sub_df

def detect_header_row(df, merged_cells_info):
    merged_a_rows = set()
    for crange in merged_cells_info:
        if crange.min_col == 1:
            for r in range(crange.min_row - 1, crange.max_row):
                merged_a_rows.add(r)
    for i, row in df.iterrows():
        a_val = str(row.iloc[0]).strip() if not pd.isna(row.iloc[0]) else ""
        filled = sum(1 for v in row if not pd.isna(v) and str(v).strip() != "")
        if i in merged_a_rows or not a_val:
            continue
        if filled >= 1:
            return i
    return 0
