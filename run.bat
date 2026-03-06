@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 門市進貨單系統 啟動中...
if not exist "inventory_data.db" (
    echo 首次執行，將建立資料庫 inventory_data.db
)
pip install -r requirements.txt -q
streamlit run app.py --server.headless true
pause
