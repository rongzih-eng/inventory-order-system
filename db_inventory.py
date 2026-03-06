# -*- coding: utf-8 -*-
"""門市進貨單系統 - 資料庫模組"""
import os
import sqlite3
import json
import hashlib
from contextlib import contextmanager
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "inventory_data.db")

ROLES = {"admin": "管理者", "keyin": "鍵單人員", "viewer": "查看人員"}


def _dict_row(cursor, row):
    return dict(zip([c[0] for c in cursor.description], row))


def get_connection():
    return sqlite3.connect(DB_PATH)


@contextmanager
def get_cursor():
    conn = get_connection()
    conn.row_factory = _dict_row
    try:
        cur = conn.cursor()
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def init_db():
    """初始化資料表"""
    with get_cursor() as cur:
        # 欄位對應設定（下貨單 → 進貨表）
        cur.execute("""
            CREATE TABLE IF NOT EXISTS column_mapping (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mapping_name VARCHAR(100) DEFAULT '預設',
                delivery_col TEXT,
                purchase_col TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(mapping_name, delivery_col)
            )
        """)
        # 進貨表紀錄
        cur.execute("""
            CREATE TABLE IF NOT EXISTS purchase_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id VARCHAR(50),
                order_date DATE,
                store_name VARCHAR(100),
                product_code VARCHAR(100),
                product_name VARCHAR(200),
                quantity REAL DEFAULT 0,
                unit VARCHAR(50),
                unit_price REAL DEFAULT 0,
                amount REAL DEFAULT 0,
                remark TEXT,
                raw_data TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # 批次紀錄（每次上傳/轉換的批次）
        cur.execute("""
            CREATE TABLE IF NOT EXISTS import_batches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id VARCHAR(50) UNIQUE NOT NULL,
                source_file VARCHAR(255),
                format_file VARCHAR(255),
                row_count INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_purchase_batch ON purchase_orders(batch_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_purchase_date ON purchase_orders(order_date)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_purchase_store ON purchase_orders(store_name)")

        # 部門編碼表（門市/部門/倉庫代號，可新增/停用，不可刪除）
        cur.execute("""
            CREATE TABLE IF NOT EXISTS dept_code (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                store_name VARCHAR(100) NOT NULL,
                department VARCHAR(100) NOT NULL,
                warehouse_code VARCHAR(50) NOT NULL,
                is_active INTEGER DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_dept_store ON dept_code(store_name)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_dept_active ON dept_code(is_active)")

        # 使用者帳號（名字/帳號/密碼/角色）
        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                display_name VARCHAR(100),
                username VARCHAR(100) UNIQUE NOT NULL,
                password_hash VARCHAR(64) NOT NULL,
                role VARCHAR(20) NOT NULL DEFAULT 'viewer',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_users_username ON users(username)")

    # 建立預設管理者（若尚無任何使用者）
    with get_cursor() as cur:
        cur.execute("SELECT COUNT(*) as n FROM users")
        if cur.fetchone()["n"] == 0:
            ph = _hash_password("admin123")
            cur.execute(
                "INSERT INTO users (display_name, username, password_hash, role) VALUES (?, ?, ?, 'admin')",
                ("管理者", "admin", ph),
            )

    # 遷移：進貨表新增 廠商代號/部門/倉庫代號
    with get_cursor() as cur:
        cur.execute("PRAGMA table_info(purchase_orders)")
        rows = cur.fetchall()
        cols = [r["name"] if isinstance(r, dict) else r[1] for r in rows]
        for col, default in [("vendor_code", "''"), ("department", "''"), ("warehouse_code", "''")]:
            if col not in cols:
                cur.execute(f"ALTER TABLE purchase_orders ADD COLUMN {col} VARCHAR(100) DEFAULT {default}")

    # 遷移：users 新增 display_name、default_store
    with get_cursor() as cur:
        cur.execute("PRAGMA table_info(users)")
        urows = cur.fetchall()
        ucols = [r["name"] if isinstance(r, dict) else r[1] for r in urows]
        if "display_name" not in ucols:
            cur.execute("ALTER TABLE users ADD COLUMN display_name VARCHAR(100)")
        if "default_store" not in ucols:
            cur.execute("ALTER TABLE users ADD COLUMN default_store VARCHAR(100)")
            cur.execute("UPDATE users SET default_store = display_name WHERE default_store IS NULL OR default_store = ''")

    # 遷移：將既有批次的廠商代號補成 000
    with get_cursor() as cur:
        cur.execute(
            "UPDATE purchase_orders SET vendor_code = '000' WHERE vendor_code IS NULL OR vendor_code = ''"
        )


def save_column_mapping(mappings: list, mapping_name: str = "預設"):
    """儲存欄位對應"""
    with get_cursor() as cur:
        cur.execute("DELETE FROM column_mapping WHERE mapping_name = ?", (mapping_name,))
        for src, tgt in mappings:
            if src and tgt:
                cur.execute(
                    "INSERT INTO column_mapping (mapping_name, delivery_col, purchase_col) VALUES (?, ?, ?)",
                    (mapping_name, src, tgt),
                )


def get_column_mapping(mapping_name: str = "預設"):
    """取得欄位對應"""
    with get_cursor() as cur:
        cur.execute(
            "SELECT delivery_col, purchase_col FROM column_mapping WHERE mapping_name = ? ORDER BY id",
            (mapping_name,),
        )
        return cur.fetchall()


def save_purchase_orders(records: list, batch_id: str):
    """儲存進貨表紀錄（含廠商代號/部門/倉庫代號）"""
    with get_cursor() as cur:
        cur.execute(
            "DELETE FROM purchase_orders WHERE batch_id = ?",
            (batch_id,),
        )
        for r in records:
            cur.execute("""
                INSERT INTO purchase_orders (
                    batch_id, order_date, store_name, product_code, product_name,
                    quantity, unit, unit_price, amount, remark, raw_data,
                    vendor_code, department, warehouse_code
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                batch_id,
                r.get("order_date"),
                r.get("store_name"),
                r.get("product_code"),
                r.get("product_name"),
                r.get("quantity", 0),
                r.get("unit", ""),
                r.get("unit_price", 0),
                r.get("amount", 0),
                r.get("remark", ""),
                json.dumps(r.get("raw_data", {}), ensure_ascii=False) if r.get("raw_data") else None,
                r.get("vendor_code") or "000",
                r.get("department", ""),
                r.get("warehouse_code", ""),
            ))


def save_batch(batch_id: str, source_file: str, format_file: str, row_count: int):
    """儲存批次資訊"""
    with get_cursor() as cur:
        cur.execute("""
            INSERT OR REPLACE INTO import_batches (batch_id, source_file, format_file, row_count, created_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
        """, (batch_id, source_file, format_file, row_count))


def get_purchase_orders(batch_id: str = None, start_date=None, end_date=None, store_name: str = None, product_name: str = None):
    """查詢進貨表紀錄（product_name 支援部分符合）"""
    with get_cursor() as cur:
        conditions = []
        params = []
        if batch_id:
            conditions.append("batch_id = ?")
            params.append(batch_id)
        if start_date:
            conditions.append("order_date >= ?")
            params.append(str(start_date)[:10])
        if end_date:
            conditions.append("order_date <= ?")
            params.append(str(end_date)[:10])
        if store_name:
            conditions.append("store_name = ?")
            params.append(store_name)
        if product_name and product_name.strip():
            conditions.append("product_name LIKE ?")
            params.append(f"%{product_name.strip()}%")
        where = " AND ".join(conditions) if conditions else "1=1"
        cur.execute(
            f"SELECT * FROM purchase_orders WHERE {where} ORDER BY order_date DESC, id",
            params,
        )
        return cur.fetchall()


def get_batches(limit: int = 20):
    """取得最近批次"""
    with get_cursor() as cur:
        cur.execute(
            "SELECT * FROM import_batches ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        return cur.fetchall()


def delete_batch(batch_id: str):
    """刪除指定批次"""
    with get_cursor() as cur:
        cur.execute("DELETE FROM purchase_orders WHERE batch_id = ?", (batch_id,))
        cur.execute("DELETE FROM import_batches WHERE batch_id = ?", (batch_id,))


def get_all_purchase_columns():
    """取得進貨表常用欄位名稱（供自動對應參考）"""
    return [
        "日期", "門市", "店名", "品號", "品名", "數量", "單位", "單價", "金額", "備註",
        "商品編碼", "商品名稱", "進貨數量", "進貨單價", "進貨金額",
    ]


# ---------- 部門編碼表 ----------

def _pad_department(val) -> str:
    """部門欄位補成 3 位數，例：8 → 008"""
    if val is None or (isinstance(val, float) and str(val) == "nan"):
        return "000"
    s = str(val).strip()
    if not s:
        return "000"
    try:
        n = int(s)
        return f"{n:03d}"
    except (ValueError, TypeError):
        return s.zfill(3) if len(s) <= 3 else s


def get_dept_by_store(store_name: str, active_only: bool = True) -> dict:
    """依門市取得部門與倉庫代號"""
    with get_cursor() as cur:
        if active_only:
            cur.execute(
                "SELECT department, warehouse_code FROM dept_code WHERE store_name = ? AND is_active = 1 LIMIT 1",
                (store_name,),
            )
        else:
            cur.execute(
                "SELECT department, warehouse_code FROM dept_code WHERE store_name = ? LIMIT 1",
                (store_name,),
            )
        row = cur.fetchone()
        if row:
            return {"department": _pad_department(row["department"]), "warehouse_code": row["warehouse_code"]}
        return {"department": "", "warehouse_code": ""}


def get_distinct_stores_from_dept(active_only: bool = True):
    """取得部門編碼表中的不重複門市清單（供搜尋選單用）"""
    with get_cursor() as cur:
        if active_only:
            cur.execute("SELECT DISTINCT store_name FROM dept_code WHERE is_active = 1 ORDER BY store_name")
        else:
            cur.execute("SELECT DISTINCT store_name FROM dept_code ORDER BY store_name")
        return [r["store_name"] for r in cur.fetchall()]


def get_all_dept_codes(active_only: bool = None):
    """取得全部部門編碼（active_only: True=僅啟用, False=僅停用, None=全部）"""
    with get_cursor() as cur:
        if active_only is True:
            cur.execute("SELECT * FROM dept_code WHERE is_active = 1 ORDER BY store_name, department")
        elif active_only is False:
            cur.execute("SELECT * FROM dept_code WHERE is_active = 0 ORDER BY store_name, department")
        else:
            cur.execute("SELECT * FROM dept_code ORDER BY store_name, department")
        return cur.fetchall()


def add_dept_code(store_name: str, department: str, warehouse_code: str):
    """新增部門編碼（部門自動補成 3 位數）"""
    with get_cursor() as cur:
        cur.execute("""
            INSERT INTO dept_code (store_name, department, warehouse_code, is_active)
            VALUES (?, ?, ?, 1)
        """, (store_name.strip(), _pad_department(department), str(warehouse_code).strip()))


def toggle_dept_code(dept_id: int, is_active: int):
    """停用/啟用部門編碼（不可刪除）"""
    with get_cursor() as cur:
        cur.execute(
            "UPDATE dept_code SET is_active = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (1 if is_active else 0, dept_id),
        )


def _hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def authenticate(username: str, password: str) -> dict:
    """驗證帳密，成功回傳 {username, role, display_name, default_store}，失敗回傳 None"""
    with get_cursor() as cur:
        cur.execute(
            "SELECT username, role, display_name, default_store FROM users WHERE username = ? AND password_hash = ?",
            (username.strip(), _hash_password(password)),
        )
        row = cur.fetchone()
        if row:
            d = dict(row)
            d["display_name"] = d.get("display_name") or d["username"]
            d["default_store"] = d.get("default_store") or ""
            return d
        return None


def get_all_users():
    """取得全部使用者（不含密碼）"""
    with get_cursor() as cur:
        cur.execute("SELECT id, display_name, username, role, default_store, created_at FROM users ORDER BY username")
        return cur.fetchall()


def add_user(display_name: str, username: str, password: str, role: str, default_store: str = None) -> bool:
    """新增使用者，回傳是否成功（帳號重複則失敗）。default_store 未填時以 display_name 帶入"""
    ds = (default_store or "").strip() or (display_name or "").strip()
    try:
        with get_cursor() as cur:
            cur.execute(
                "INSERT INTO users (display_name, username, password_hash, role, default_store) VALUES (?, ?, ?, ?, ?)",
                ((display_name or "").strip(), username.strip(), _hash_password(password), role, ds),
            )
        return True
    except sqlite3.IntegrityError:
        return False


def update_user(user_id: int, display_name: str = None, password: str = None, role: str = None, default_store: str = None) -> bool:
    """更新使用者（名字、密碼、角色、預設門市）"""
    with get_cursor() as cur:
        if display_name is not None:
            cur.execute("UPDATE users SET display_name = ? WHERE id = ?", (display_name.strip(), user_id))
        if password:
            cur.execute("UPDATE users SET password_hash = ? WHERE id = ?", (_hash_password(password), user_id))
        if role is not None:
            cur.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
        if default_store is not None:
            cur.execute("UPDATE users SET default_store = ? WHERE id = ?", (default_store.strip(), user_id))
    return True


def delete_user(user_id: int) -> bool:
    """刪除使用者"""
    with get_cursor() as cur:
        cur.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return True


def get_user_by_username(username: str) -> dict:
    """依帳號取得使用者（不含密碼）"""
    with get_cursor() as cur:
        cur.execute("SELECT id, display_name, username, role, default_store FROM users WHERE username = ?", (username.strip(),))
        return cur.fetchone()


def username_exists(username: str) -> bool:
    """檢查帳號是否已存在"""
    with get_cursor() as cur:
        cur.execute("SELECT 1 FROM users WHERE username = ?", (username.strip(),))
        return cur.fetchone() is not None


def _normalize_role(vv: str) -> str:
    """將角色字串正規化為 admin/keyin/viewer"""
    v = (vv or "").strip().lower()
    if v in ("admin", "管理者"):
        return "admin"
    if v in ("keyin", "鍵單人員", "键单人员"):
        return "keyin"
    if v in ("viewer", "查看人員", "查看人员"):
        return "viewer"
    return "viewer"


def _parse_user_row(r: dict) -> tuple:
    """解析單列為 (display_name, username, password, role, default_store)，若無效回傳 None"""
    display_name = username = password = role = default_store = ""
    for k, v in r.items():
        kk = str(k).strip()
        vv = str(v).strip() if v else ""
        if kk in ("名字", "姓名", "name", "display_name"):
            display_name = vv
        elif kk in ("帳號", "帳号", "username"):
            username = vv
        elif kk in ("密碼", "密码", "password"):
            password = vv
        elif kk in ("角色", "role"):
            role = _normalize_role(vv)
        elif kk in ("預設門市", "预设门市", "default_store"):
            default_store = vv
    if not username or not password:
        return None
    ds = default_store or display_name
    return (display_name, username, password, role or "viewer", ds)


def import_users_from_excel(rows: list) -> tuple:
    """
    批次匯入使用者（僅新增，不覆蓋）
    回傳 (success: bool, message: str)
    若檔案內有重複帳號或與 DB 重複，回傳 (False, "帳號有重複，請檢查後重新上傳")，不寫入任何資料
    """
    to_add = []
    seen = set()
    existing_usernames = {u["username"] for u in get_all_users()}

    for r in rows:
        parsed = _parse_user_row(r)
        if not parsed:
            continue
        display_name, username, password, role, default_store = parsed
        if username in seen:
            return (False, "帳號有重複，請檢查後重新上傳")
        if username in existing_usernames:
            return (False, "帳號有重複，請檢查後重新上傳")
        seen.add(username)
        to_add.append((display_name, username, password, role if role in ("admin", "keyin", "viewer") else "viewer", default_store))

    with get_cursor() as cur:
        for display_name, username, password, role, default_store in to_add:
            cur.execute(
                "INSERT INTO users (display_name, username, password_hash, role, default_store) VALUES (?, ?, ?, ?, ?)",
                (display_name, username, _hash_password(password), role, default_store),
            )
    return (True, f"已新增 {len(to_add)} 筆帳號")


def import_dept_codes(rows: list):
    """批次匯入部門編碼（新增，不覆蓋）"""
    with get_cursor() as cur:
        for r in rows:
            store = str(r.get("門市", r.get("store_name", ""))).strip()
            dept = str(r.get("部門", r.get("department", ""))).strip()
            wh = str(r.get("倉庫代號", r.get("warehouse_code", ""))).strip()
            if store and dept and wh:
                cur.execute("""
                    INSERT INTO dept_code (store_name, department, warehouse_code, is_active)
                    VALUES (?, ?, ?, 1)
                """, (store, _pad_department(dept), wh))
