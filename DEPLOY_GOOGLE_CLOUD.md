# 門市進貨單系統 - Google 雲端部署指南

提供兩種部署方式，依需求選擇。

---

## 方式一：Google Cloud Run（推薦，無需管理伺服器）

### 前置準備
1. 安裝 [Google Cloud SDK](https://cloud.google.com/sdk/docs/install)
2. 登入：`gcloud auth login`
3. 設定專案：`gcloud config set project 您的專案ID`

### 步驟

#### 1. 建立專案（若尚未建立）
```bash
gcloud projects create 您的專案ID --name="門市進貨單"
gcloud config set project 您的專案ID
```

#### 2. 啟用必要 API
```bash
gcloud services enable run.googleapis.com
gcloud services enable artifactregistry.googleapis.com
gcloud services enable cloudbuild.googleapis.com
```

#### 3. 部署（一鍵建置並部署）
```bash
cd inventory_order_system
gcloud run deploy inventory-order \
  --source . \
  --region asia-east1 \
  --allow-unauthenticated \
  --memory 512Mi
```

- `--source .`：從目前目錄建置 Docker 映像並部署
- `--region asia-east1`：台灣區域，可改為 `asia-northeast1`（東京）等
- `--allow-unauthenticated`：允許不登入 Google 即可使用
- `--memory 512Mi`：記憶體配置

#### 4. 取得網址
部署完成後會顯示服務網址，例如：
```
https://inventory-order-xxxxx-an.a.run.app
```

### ⚠️ 資料持久化說明（Cloud Run）
- Cloud Run 使用**臨時儲存**，關機或縮減實例時，SQLite 資料可能遺失
- 若需**長期保存資料**，請改用下方「方式二」或使用 Cloud SQL

---

## 方式二：Google Compute Engine（VM，資料永久保存）

適合需要持久儲存、多門市同時使用的情境。

### 步驟

#### 1. 建立 VM
```bash
gcloud compute instances create inventory-vm \
  --zone=asia-east1-b \
  --machine-type=e2-micro \
  --image-family=debian-12 \
  --image-project=debian-cloud
```

#### 2. SSH 連線
```bash
gcloud compute ssh inventory-vm --zone=asia-east1-b
```

#### 3. 在 VM 上安裝環境
```bash
# 安裝 Python
sudo apt update
sudo apt install -y python3 python3-pip python3-venv

# 建立應用目錄
mkdir -p ~/inventory
cd ~/inventory
```

#### 4. 上傳檔案
從本機將以下檔案上傳到 VM（可用 `gcloud compute scp`）：
- `app.py`
- `db_inventory.py`
- `data_processor.py`
- `requirements.txt`

```bash
# 在本機執行（請改為實際路徑）
gcloud compute scp app.py db_inventory.py data_processor.py requirements.txt inventory-vm:~/inventory/ --zone=asia-east1-b
```

#### 5. 在 VM 上啟動應用
```bash
cd ~/inventory
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# 背景執行 Streamlit
nohup streamlit run app.py --server.port=8501 --server.address=0.0.0.0 &
```

#### 6. 設定防火牆
```bash
gcloud compute firewall-rules create allow-streamlit \
  --allow tcp:8501 \
  --source-ranges 0.0.0.0/0 \
  --description "Allow Streamlit"
```

#### 7. 取得 VM 對外 IP
```bash
gcloud compute instances describe inventory-vm --zone=asia-east1-b --format='get(networkInterfaces[0].accessConfigs[0].natIP)'
```

門市人員可透過 `http://VM的IP:8501` 存取。

### 使用 systemd 開機自動啟動（可選）
建立 `/etc/systemd/system/inventory.service`：
```ini
[Unit]
Description=門市進貨單系統
After=network.target

[Service]
Type=simple
User=您的使用者名
WorkingDirectory=/home/您的使用者名/inventory
ExecStart=/home/您的使用者名/inventory/venv/bin/streamlit run app.py --server.port=8501 --server.address=0.0.0.0
Restart=always

[Install]
WantedBy=multi-user.target
```
```bash
sudo systemctl enable inventory
sudo systemctl start inventory
```

---

## 安全建議
- 若只希望特定人員使用，可設定 Cloud IAP（Identity-Aware Proxy）或於應用內加入登入機制
- 建議使用 HTTPS（Cloud Run 預設提供；GCE 可搭配負載平衡器）

## 費用概估
- **Cloud Run**：依用量計費，輕度使用約每月幾十元台幣
- **Compute Engine e2-micro**：免費額度內或約每月數百元台幣
