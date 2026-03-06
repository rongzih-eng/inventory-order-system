# 門市進貨單系統 - Google Cloud Run 部署用
FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py db_inventory.py data_processor.py ./
COPY .streamlit .streamlit

# Cloud Run 預設 port 8080
ENV STREAMLIT_SERVER_PORT=8080
EXPOSE 8080

CMD ["streamlit", "run", "app.py", "--server.port=8080", "--server.address=0.0.0.0"]
