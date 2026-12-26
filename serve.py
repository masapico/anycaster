"""起動用。待ち受け番号を先に確保し、二重起動で実行中の一時フォルダを消さないようにする。"""
import os
import socket
import sys

import uvicorn

RUN = "run.bat" if sys.platform == "win32" else "run.sh"
port = int(os.environ.get("PORT", 8000))
host = os.environ.get("HOST", "0.0.0.0")
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
if sys.platform == "win32":
    s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
else:
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    s.bind((host, port))
except OSError:
    sys.exit(f"{port}番は使用中です。AnyCaster が既に起動しているか、別のソフトが使っています。{RUN} の PORT を変えると別の番号で起動できます。")
if __name__ == "__main__":
    shown = socket.gethostname() if host == "0.0.0.0" else host
    print(f"AnyCaster を起動します。ブラウザで http://{shown}:{port}/ を開いてください。止めるときは Ctrl+C を押します。", flush=True)
    uvicorn.Server(uvicorn.Config("app.main:app", log_level="warning", access_log=False)).run(sockets=[s])
