# -*- coding: utf-8 -*-
"""門市進貨單系統 - 資料處理與欄位對應"""
import re
import pandas as pd
from datetime import datetime

SHEET_DELIVERY = "下貨單"

# 門市清單（可納入進貨表的門市）
STORES = [
    "馬賽", "五結", "中正", "中正南", "義成", "北成", "校舍", "女中", "宜蘭", "礁溪",  # 宜蘭區
    "中埔", "力行", "大業", "五福", "南竹", "大竹", "中北", "內壢", "昆明", "東勇", "八德", "大有",  # 桃園區
    "新莊", "泰山", "汐止區", "中和區", "內湖區", "長興",  # 其他區
    "宜倉", "萬隆", "嘉興", "福德", "虎林",  # 其他
]

# 區名稱（非門市，請忽略）
REGIONS_TO_IGNORE = {"宜蘭區", "桃園區", "微講究", "其他區"}


def read_delivery_excel(file_obj, sheet_name: str = SHEET_DELIVERY) -> pd.DataFrame:
    """讀取下貨明細 Excel，分頁名稱：下貨單"""
    xl = pd.ExcelFile(file_obj)
    if sheet_name not in xl.sheet_names:
        candidates = [s for s in xl.sheet_names if "下貨" in s or "delivery" in s.lower()]
        sheet_name = candidates[0] if candidates else xl.sheet_names[0]
    df = pd.read_excel(file_obj, sheet_name=sheet_name, header=0)
    df.columns = [str(c).strip() for c in df.columns]
    return df


def _parse_order_date_from_filename(filename: str) -> str:
    """
    進貨日 = 檔案名稱前四位數
    0206 → 2/6 (2月6日)，年份用當年
    """
    if not filename:
        return datetime.now().strftime("%Y-%m-%d")
    # 取檔名（不含路徑）的前幾位數字
    name = filename.split("/")[-1].split("\\")[-1]
    digits = re.findall(r"\d+", name)
    if not digits:
        return datetime.now().strftime("%Y-%m-%d")
    first_num = digits[0]
    if len(first_num) >= 4:
        mm = int(first_num[:2])  # 月
        dd = int(first_num[2:4])  # 日
    elif len(first_num) >= 2:
        mm = int(first_num[:2])
        dd = 1
    else:
        return datetime.now().strftime("%Y-%m-%d")
    if 1 <= mm <= 12 and 1 <= dd <= 31:
        year = datetime.now().year
        return f"{year}-{mm:02d}-{dd:02d}"
    return datetime.now().strftime("%Y-%m-%d")


def _safe_number(val, default=0):
    """安全轉數字"""
    if val is None or (isinstance(val, float) and pd.isna(val)) or val == "":
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def _find_column(df: pd.DataFrame, keywords: list) -> str:
    """依關鍵字尋找欄位名稱"""
    for col in df.columns:
        for kw in keywords:
            if kw in col:
                return col
    return ""


def extract_purchase_from_delivery(df_delivery: pd.DataFrame, filename: str = "") -> list:
    """
    從下貨明細提取每間分店的商品數量，生成進貨表
    - 忽略 單位=箱 的列（非商品）
    - 只取有效門市（排除 宜蘭區、桃園區、微講究、其他區）
    - 輸出格式：進貨日/門市/商品名稱/產品代號/數量/單價（單價預設 0）
    """
    order_date = _parse_order_date_from_filename(filename)

    # 找欄位：單位、商品名稱、POS編號
    unit_col = _find_column(df_delivery, ["單位", "unit"])
    product_col = _find_column(df_delivery, ["商品名稱", "品名", "商品", "name"])
    pos_col = _find_column(df_delivery, ["POS編號", "產品代號", "品號", "料號", "編號", "code"])

    if not product_col:
        product_col = df_delivery.columns[0] if len(df_delivery.columns) > 0 else ""

    # 門市欄位：欄位名稱需對應到有效門市（支援「馬賽店」等變體）
    # 優先排除區名稱：宜蘭區≠宜蘭（門市），桃園區≠桃園
    def col_to_store(col_name: str) -> str:
        c = str(col_name).strip()
        # 若為區名稱（宜蘭區、桃園區等），一律排除，不可對應到門市
        if c in REGIONS_TO_IGNORE:
            return ""
        for region in REGIONS_TO_IGNORE:
            if region in c:  # 如「宜蘭區」包含於欄位名
                return ""
        if c in STORES:
            return c
        for s in STORES:
            if s in c or c in s:  # 馬賽店 → 馬賽；但宜蘭區已在上方排除
                return s
        return ""

    store_cols = [(c, col_to_store(c)) for c in df_delivery.columns if col_to_store(c)]

    records = []
    for idx, row in df_delivery.iterrows():
        # 忽略 單位=箱 的列
        if unit_col:
            unit_val = str(row.get(unit_col, "")).strip()
            if unit_val == "箱":
                continue

        product_name = str(row.get(product_col, "")).strip() if product_col else ""
        if not product_name or pd.isna(row.get(product_col)):
            continue

        product_code = str(row.get(pos_col, "")).strip() if pos_col else ""

        for store_col, store_name in store_cols:
            qty = _safe_number(row.get(store_col), 0)
            if qty <= 0:
                continue
            if store_name in REGIONS_TO_IGNORE:
                continue
            records.append({
                "order_date": order_date,
                "store_name": store_name,
                "product_name": product_name,
                "product_code": product_code,
                "quantity": qty,
                "unit_price": 0,
            })
    return records


def records_to_purchase_dataframe(records: list) -> pd.DataFrame:
    """進貨表格式：進貨日/門市/商品名稱/產品代號/數量/單價"""
    if not records:
        return pd.DataFrame()
    df = pd.DataFrame(records)
    df = df[["order_date", "store_name", "product_name", "product_code", "quantity", "unit_price"]]
    df.columns = ["進貨日", "門市", "商品名稱", "產品代號", "數量", "單價"]
    return df
