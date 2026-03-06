# -*- coding: utf-8 -*-
"""
門市進貨單系統
下貨明細 → 進貨表轉換，資料存本地 SQLite
支援帳號密碼登入與角色權限（管理者/鍵單人員/查看人員）
"""
import io
import re
from datetime import datetime, date

import streamlit as st
import pandas as pd

import db_inventory as db
from data_processor import (
    read_delivery_excel,
    extract_purchase_from_delivery,
    records_to_purchase_dataframe,
    SHEET_DELIVERY,
    STORES,
    REGIONS_TO_IGNORE,
)

st.set_page_config(
    page_title="門市進貨單系統",
    page_icon="📦",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
    .main-header { font-size: 1.6rem; font-weight: 700; color: #1e3a5f; margin-bottom: 1rem; }
    .local-badge { background: #10b981; color: white; padding: 0.2rem 0.5rem; border-radius: 0.3rem; font-size: 0.8rem; }
    .block-container { padding: 1.5rem 2rem; }
</style>
""", unsafe_allow_html=True)


def _pad_department(val):
    """部門補成 3 位數，例：8 → 008"""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return "000"
    s = str(val).strip()
    if not s:
        return "000"
    try:
        return f"{int(s):03d}"
    except (ValueError, TypeError):
        return s.zfill(3) if len(s) <= 3 else s


def init_session():
    if "db_initialized" not in st.session_state:
        try:
            db.init_db()
            st.session_state.db_initialized = True
        except Exception as e:
            import traceback
            st.error(f"資料庫初始化失敗：{e}")
            st.code(traceback.format_exc())
    if "user" not in st.session_state:
        st.session_state.user = None


def page_login():
    """登入頁面"""
    st.markdown('<p class="main-header">🔐 門市進貨單系統</p>', unsafe_allow_html=True)
    st.markdown("請輸入帳號密碼登入")
    with st.form("login_form"):
        username = st.text_input("帳號")
        password = st.text_input("密碼", type="password")
        if st.form_submit_button("登入"):
            user = db.authenticate(username, password)
            if user:
                st.session_state.user = user
                st.success("登入成功")
                st.rerun()
            else:
                st.error("帳號或密碼錯誤")


def require_login():
    """若未登入則顯示登入頁並中斷"""
    if not st.session_state.get("user"):
        page_login()
        st.stop()


def can_upload():
    """是否有上傳權限（鍵單人員、管理者）"""
    u = st.session_state.get("user")
    return u and u.get("role") in ("admin", "keyin")


def can_delete_batch():
    """是否有批次刪除權限（鍵單人員、管理者）"""
    u = st.session_state.get("user")
    return u and u.get("role") in ("admin", "keyin")


def can_download():
    """是否有下載權限（所有人登入後皆可）"""
    return bool(st.session_state.get("user"))


def is_admin():
    return st.session_state.get("user", {}).get("role") == "admin"


def page_upload_and_query():
    """上傳與轉換（上半部）+ 進貨表查詢（下半部）"""
    # ========== 上半部：上傳與轉換（僅鍵單、管理者可見）==========
    if can_upload():
        st.markdown(
            '<p class="main-header">📤 上傳與轉換 <span class="local-badge">本機資料庫</span></p>',
            unsafe_allow_html=True,
        )
        st.markdown("""
        上傳 **下貨明細** Excel（分頁「下貨單」），系統將：
        - 提取每間分店的商品數量
        - 忽略 單位=箱 的列
        - 進貨日取自檔名前 4 位數（例：`0206下貨.xlsx` → 2/6）
        """)

        st.subheader("下貨明細")
        st.caption(f"Excel 檔案，需包含分頁「{SHEET_DELIVERY}」。可一次選擇多個檔案上傳。")
        delivery_files = st.file_uploader(
            "下貨明細 (Excel)",
            type=["xlsx", "xls"],
            key="delivery_upload",
            accept_multiple_files=True,
        )

        if delivery_files:
            all_records = []
            all_previews = []
            for delivery_file in delivery_files:
                try:
                    df_delivery = read_delivery_excel(delivery_file)
                    records = extract_purchase_from_delivery(df_delivery, delivery_file.name)
                    all_previews.append((delivery_file.name, df_delivery, records))
                    all_records.extend(records)
                except Exception as e:
                    st.error(f"檔案 {delivery_file.name} 讀取失敗：{e}")

            if all_previews:
                for fname, df_del, recs in all_previews:
                    with st.expander(f"📄 {fname}（{len(recs)} 筆）"):
                        st.dataframe(df_del.head(10) if not df_del.empty else pd.DataFrame(), use_container_width=True, hide_index=True)

                if all_records:
                    df_out = records_to_purchase_dataframe(all_records)
                    st.caption(f"合計 {len(all_records)} 筆（格式：進貨日 / 門市 / 商品名稱 / 產品代號 / 數量 / 單價）")
                    st.dataframe(df_out.head(15), use_container_width=True, hide_index=True)

                    if st.button("✅ 轉換並存入資料庫", type="primary"):
                        batch_id = datetime.now().strftime("%Y%m%d_%H%M%S")
                        dept_cache = {}
                        for r in all_records:
                            sn = r["store_name"]
                            if sn not in dept_cache:
                                dept_cache[sn] = db.get_dept_by_store(sn)
                        db_records = [
                            {
                                "order_date": r["order_date"],
                                "store_name": r["store_name"],
                                "product_name": r["product_name"],
                                "product_code": r["product_code"],
                                "quantity": r["quantity"],
                                "unit_price": r["unit_price"],
                                "vendor_code": "000",
                                "department": dept_cache.get(r["store_name"], {}).get("department", ""),
                                "warehouse_code": dept_cache.get(r["store_name"], {}).get("warehouse_code", ""),
                            }
                            for r in all_records
                        ]
                        source_names = ", ".join(f.name for f in delivery_files)
                        db.save_purchase_orders(db_records, batch_id)
                        db.save_batch(batch_id, source_names, "-", len(db_records))
                        st.success(f"完成！已存入 {len(db_records)} 筆（{len(delivery_files)} 個檔案），批次：{batch_id}")
                        st.balloons()
                        st.rerun()
                else:
                    st.warning("未提取到資料，請確認下貨單是否含商品名稱、POS編號及門市欄位，單位=箱 的列會被忽略。")
    else:
        st.markdown('<p class="main-header">📋 進貨表查詢</p>', unsafe_allow_html=True)
        st.caption("您的權限僅可查詢與下載進貨表。")

    # ========== 下半部：進貨表查詢 ==========
    st.markdown("---")
    st.subheader("📋 進貨表查詢")

    store_options = ["全部"] + db.get_distinct_stores_from_dept()
    if not store_options:
        store_options = ["全部"]
    saved_store = st.session_state.get("query_store")
    if saved_store is None:
        u = db.get_user_by_username(st.session_state.get("user", {}).get("username", ""))
        saved_store = (u or {}).get("default_store", "") or ""
    store_default_idx = store_options.index(saved_store) if saved_store and saved_store in store_options else 0
    saved_date = st.session_state.get("query_date")
    if saved_date is None:
        saved_date = date.today()

    col1, col2, col3, col4 = st.columns(4)
    with col1:
        query_date = st.date_input("進貨日", value=saved_date, key="query_date")
    with col2:
        store_filter = st.selectbox(
            "門市篩選",
            options=store_options,
            index=store_default_idx,
            help="資料來源：部門編碼表門市欄位",
            key="store_filter_select",
        )
    with col3:
        product_filter = st.text_input(
            "商品名稱",
            value=st.session_state.get("query_product", ""),
            placeholder="輸入關鍵字搜尋...",
            key="product_filter",
        )
    with col4:
        if st.button("查詢"):
            st.session_state.query_store = store_filter if store_filter != "全部" else ""
            st.session_state.query_product = product_filter.strip() if product_filter else ""

    query_date_val = st.session_state.get("query_date", query_date)
    store_filter_val = st.session_state.get("query_store")
    if store_filter_val is None:
        store_filter_val = store_filter if store_filter != "全部" else ""
    product_filter_val = st.session_state.get("query_product", product_filter.strip() if product_filter else "")

    date_str = query_date_val.strftime("%Y-%m-%d") if hasattr(query_date_val, "strftime") else str(query_date_val)[:10]
    records = db.get_purchase_orders(
        start_date=date_str,
        end_date=date_str,
        store_name=store_filter_val if store_filter_val else None,
        product_name=product_filter_val if product_filter_val else None,
    )

    if not records:
        st.info("該日期尚無進貨資料，請先上傳並轉換，或選擇其他日期。")
        return
    if not records:
        st.warning("查無資料")
        return

    df = pd.DataFrame(records)
    dept_series = df["department"] if "department" in df.columns else pd.Series([""] * len(df))
    dept_padded = dept_series.apply(_pad_department)

    def _col(c, default):
        return df[c] if c in df.columns else pd.Series([default] * len(df))

    df_display = pd.DataFrame({
        "門市": _col("store_name", ""),
        "序號": range(1, len(df) + 1),
        "進貨日": _col("order_date", ""),
        "廠商代號": _col("vendor_code", "000"),
        "部門": dept_padded,
        "倉庫代號": _col("warehouse_code", ""),
        "商品名稱": _col("product_name", ""),
        "產品代號": _col("product_code", ""),
        "數量": _col("quantity", 0),
        "單價": _col("unit_price", 0),
    })
    st.dataframe(df_display, use_container_width=True, hide_index=True)

    if can_download():
        df_download = pd.DataFrame({
            "序號": range(1, len(df) + 1),
            "進貨日": _col("order_date", ""),
            "廠商代號": _col("vendor_code", "000"),
            "部門": dept_padded,
            "倉庫代號": _col("warehouse_code", ""),
            "商品名稱": _col("product_name", ""),
            "產品代號": _col("product_code", ""),
            "數量": _col("quantity", 0),
            "單價": _col("unit_price", 0),
        })
        buffer = io.BytesIO()
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            df_download.to_excel(writer, index=False, sheet_name="進貨表")
        dl_time = datetime.now().strftime("%Y%m%d-%H%M")
        store_label = store_filter_val if store_filter_val else "全部"
        safe_store = re.sub(r'[\\/*?:"<>|]', "", store_label)
        file_name = f"{safe_store}{dl_time}.xlsx"
        st.download_button(
            "📥 下載進貨表 Excel",
            data=buffer.getvalue(),
            file_name=file_name,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )


def page_settings():
    """部門編碼表 + 批次管理 + 門市清單與規則"""
    st.markdown('<p class="main-header">📑 部門編碼表</p>', unsafe_allow_html=True)
    st.caption("欄位：門市 / 部門 / 倉庫代號。可新增、停用（不可刪除）、檔案上傳。")

    if is_admin():
        with st.expander("➕ 新增一筆"):
            c1, c2, c3 = st.columns(3)
            with c1:
                new_store = st.text_input("門市", key="dept_new_store")
            with c2:
                new_dept = st.text_input("部門", key="dept_new_dept")
            with c3:
                new_wh = st.text_input("倉庫代號", key="dept_new_wh")
            if st.button("新增"):
                if new_store and new_dept and new_wh:
                    db.add_dept_code(new_store, new_dept, new_wh)
                    st.success("已新增")
                    st.rerun()
                else:
                    st.warning("請填寫門市、部門、倉庫代號")

        with st.expander("📤 檔案上傳匯入"):
            dept_file = st.file_uploader("Excel 或 CSV（欄位：門市/部門/倉庫代號）", type=["xlsx", "xls", "csv"], key="dept_upload")
            if dept_file and st.button("匯入"):
                try:
                    if dept_file.name.endswith(".csv"):
                        df = pd.read_csv(dept_file, encoding="utf-8-sig")
                    else:
                        df = pd.read_excel(dept_file)
                    df.columns = [str(c).strip() for c in df.columns]
                    rows = df.to_dict("records")
                    db.import_dept_codes(rows)
                    st.success(f"已匯入 {len(rows)} 筆")
                    st.rerun()
                except Exception as e:
                    st.error(str(e))

    show_filter = st.radio("顯示", ["全部", "僅啟用", "僅停用"], horizontal=True, key="dept_show")
    active_only = {"全部": None, "僅啟用": True, "僅停用": False}[show_filter]
    rows = db.get_all_dept_codes(active_only=active_only)
    if rows:
        df = pd.DataFrame(rows)
        df_disp = df[["store_name", "department", "warehouse_code", "is_active"]].copy()
        df_disp["department"] = df_disp["department"].apply(_pad_department)
        df_disp.columns = ["門市", "部門", "倉庫代號", "狀態"]
        df_disp["狀態"] = df_disp["狀態"].map({1: "啟用", 0: "停用"})
        st.dataframe(df_disp, use_container_width=True, hide_index=True)
        if is_admin():
            for r in rows:
                sid = r["id"]
                status = "啟用" if r["is_active"] else "停用"
                with st.expander(f"ID {sid} | {r['store_name']} / {r['department']} / {r['warehouse_code']} | {status}"):
                    if st.button("停用" if r["is_active"] else "啟用", key=f"toggle_{sid}"):
                        db.toggle_dept_code(sid, 0 if r["is_active"] else 1)
                        st.rerun()
    else:
        st.info("尚無部門編碼資料")

    st.markdown("---")
    st.markdown('<p class="main-header">🗂 批次管理</p>', unsafe_allow_html=True)
    batches = db.get_batches()
    if batches and can_delete_batch():
        for b in batches:
            with st.expander(f"{b['batch_id']} - {b['row_count']} 筆 (來源: {b['source_file']})"):
                if st.button("刪除此批次", key=f"del_{b['batch_id']}"):
                    db.delete_batch(b["batch_id"])
                    st.rerun()
    elif batches:
        st.dataframe(pd.DataFrame(batches)[["batch_id", "row_count", "source_file"]], use_container_width=True, hide_index=True)
    else:
        st.info("尚無批次資料")

    st.markdown("---")
    st.markdown('<p class="main-header">📖 門市清單與規則</p>', unsafe_allow_html=True)
    st.markdown("**有效門市**（會納入進貨表）：")
    st.code(", ".join(STORES))
    st.markdown("**忽略項目**（區數量，不納入）：")
    st.code(", ".join(REGIONS_TO_IGNORE))
    st.markdown("""
    - 單位=**箱** 的列視為非商品，不納入
    - **進貨日**：檔名前 4 位數字，如 `0206` → 2 月 6 日
    - **產品代號**：POS編號
    - **單價**：預設 0
    """)


def page_accounts():
    """帳號管理（含個人設定 + 管理者專用）"""
    st.markdown('<p class="main-header">👤 帳號管理</p>', unsafe_allow_html=True)

    # 個人設定：所有人可修改自己的名字、密碼
    st.subheader("個人設定")
    user = st.session_state.user
    u = db.get_user_by_username(user["username"])
    if u:
        st.text_input("帳號", value=u["username"], disabled=True, key="my_username")
        new_name = st.text_input("名字", value=u.get("display_name") or "", key="my_display_name")
        new_default_store = st.text_input("預設門市", value=u.get("default_store") or u.get("display_name") or "", key="my_default_store",
                                         help="進貨表查詢時，門市篩選預設顯示此門市")
        new_pw = st.text_input("新密碼（留空不變）", type="password", key="my_password")
        if st.button("儲存個人設定"):
            db.update_user(u["id"], display_name=new_name, default_store=new_default_store, password=new_pw if new_pw else None)
            st.session_state.user["display_name"] = new_name
            st.session_state.user["default_store"] = new_default_store
            st.success("已更新")
            st.rerun()
    st.markdown("---")

    # 以下僅管理者
    if not is_admin():
        st.caption("管理者可於此處管理所有帳號。")
        return

    st.subheader("帳號管理（管理者）")
    # Excel 批次上傳（僅新增，不覆蓋；重複則不存檔並跳出錯誤）
    with st.expander("📤 Excel 批次上傳帳號"):
        st.caption("Excel 欄位：**名字**、**帳號**、**密碼**、**角色**、**預設門市**（預設門市可省略，會帶入名字）。僅新增，不覆蓋。若帳號有重複（檔案內或與既有帳號），將顯示錯誤且不存檔。")
        acc_file = st.file_uploader("上傳帳號 Excel", type=["xlsx", "xls", "csv"], key="acc_upload")
        if acc_file and st.button("匯入帳號"):
            try:
                if acc_file.name.endswith(".csv"):
                    df = pd.read_csv(acc_file, encoding="utf-8-sig")
                else:
                    df = pd.read_excel(acc_file)
                df.columns = [str(c).strip() for c in df.columns]
                rows = df.to_dict("records")
                ok, msg = db.import_users_from_excel(rows)
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)
            except Exception as e:
                st.error(str(e))

    # 新增單筆
    with st.expander("➕ 新增帳號"):
        c1, c2, c3, c4, c5 = st.columns(5)
        with c1:
            new_name = st.text_input("名字", key="new_display_name")
        with c2:
            new_user = st.text_input("帳號", key="new_username")
        with c3:
            new_pw = st.text_input("密碼", type="password", key="new_password")
        with c4:
            new_default_store = st.text_input("預設門市", key="new_default_store", placeholder="同名字")
        with c5:
            new_role = st.selectbox("角色", options=["admin", "keyin", "viewer"],
                                    format_func=lambda x: db.ROLES.get(x, x), key="new_role")
        if st.button("新增帳號"):
            if new_user and new_pw:
                ds = new_default_store.strip() if new_default_store else new_name
                if db.add_user(new_name, new_user, new_pw, new_role, default_store=ds):
                    st.success("已新增")
                    st.rerun()
                else:
                    st.error("帳號已存在")
            else:
                st.warning("請填寫帳號與密碼")

    # 列表：修改、刪除
    users = db.get_all_users()
    if not users:
        st.info("尚無帳號")
        return
    df = pd.DataFrame(users)
    df["role"] = df["role"].map(db.ROLES)
    disp_cols = ["display_name", "username", "default_store", "role", "created_at"]
    disp_cols = [c for c in disp_cols if c in df.columns]
    st.dataframe(df[disp_cols].rename(columns={"display_name": "名字", "username": "帳號", "default_store": "預設門市", "role": "角色"}), use_container_width=True, hide_index=True)

    for u in users:
        uid = u["id"]
        label = u.get("display_name") or u["username"]
        with st.expander(f"編輯 {label} — 帳號：{u['username']}（唯一值，不可修改）"):
            st.text_input("帳號", value=u["username"], disabled=True, key=f"ro_username_{uid}")
            new_name = st.text_input("名字", value=u.get("display_name") or "", key=f"edit_name_{uid}")
            new_default_store = st.text_input("預設門市", value=u.get("default_store") or u.get("display_name") or "", key=f"edit_default_store_{uid}")
            new_pw = st.text_input("新密碼（留空不變）", type="password", key=f"edit_pw_{uid}")
            new_role = st.selectbox("角色", options=["admin", "keyin", "viewer"],
                                    index=["admin", "keyin", "viewer"].index(u["role"]) if u["role"] in ("admin", "keyin", "viewer") else 2,
                                    format_func=lambda x: db.ROLES.get(x, x), key=f"edit_role_{uid}")
            c1, c2 = st.columns(2)
            with c1:
                if st.button("儲存", key=f"save_{uid}"):
                    db.update_user(uid, display_name=new_name, default_store=new_default_store, password=new_pw if new_pw else None, role=new_role)
                    st.success("已更新")
                    st.rerun()
            with c2:
                if u["username"] != st.session_state.get("user", {}).get("username"):
                    if st.button("刪除", key=f"del_{uid}"):
                        db.delete_user(uid)
                        st.success("已刪除")
                        st.rerun()


def main():
    init_session()
    require_login()

    user = st.session_state.user
    role_label = db.ROLES.get(user["role"], user["role"])
    st.sidebar.title("📦 門市進貨單系統")
    disp_name = user.get("display_name") or user["username"]
    st.sidebar.markdown(f"**{disp_name}** ({role_label})")
    st.sidebar.markdown("---")

    pages = ["上傳與查詢", "帳號管理"]
    if can_delete_batch():
        pages.append("設定與管理")
    page = st.sidebar.radio("選擇頁面", pages, label_visibility="collapsed")

    st.sidebar.markdown("---")
    if st.sidebar.button("🚪 登出", use_container_width=True):
        st.session_state.user = None
        st.rerun()

    if page == "上傳與查詢":
        page_upload_and_query()
    elif page == "帳號管理":
        page_accounts()
    elif page == "設定與管理":
        page_settings()


if __name__ == "__main__":
    main()
