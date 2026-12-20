Set WshShell = CreateObject("WScript.Shell") 
WshShell.Run "cmd /c cd /d ""C:\Users\SOFT ZONE\egypt_car_auction"" && "".venv\Scripts\python.exe"" -m uvicorn app.main:app --host 127.0.0.1 --port 8000", 0, False 
WScript.Sleep 2000 
WshShell.Run "chrome ""http://127.0.0.1:8000/docs""", 1, False
