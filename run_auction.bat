@echo off
cd /d "C:\Users\SOFT ZONE\egypt_car_auction"
start "CarAuctionServer" /min ".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
timeout /t 2 /nobreak >nul
start "" chrome "file:///C:/Users/SOFT%%20ZONE/egypt_car_auction/frontend/index.html"
