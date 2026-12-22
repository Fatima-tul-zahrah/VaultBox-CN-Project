import json
import os
import socket

HOST = "0.0.0.0"
PORT = 5022
CHUNK_SIZE = 65536  # 64 KB ek tukda

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STORAGE_DIR = os.path.join(BASE_DIR, "server_storage")
os.makedirs(STORAGE_DIR, exist_ok=True)


def recv_line(conn):
    buffer = bytearray()
    while True:
        data = conn.recv(1)
        if not data:
            return None
        if data == b"\n":
            return buffer.decode("utf-8", errors="replace")
        buffer.extend(data)


def send_json(conn, obj):
    message = json.dumps(obj) + "\n"
    conn.sendall(message.encode("utf-8"))


def handle_list(conn):
    files = []
    for name in sorted(os.listdir(STORAGE_DIR)):
        full_path = os.path.join(STORAGE_DIR, name)
        if os.path.isfile(full_path):
            files.append({
                "name": name,
                "size": os.path.getsize(full_path),
            })
    send_json(conn, {"status": "OK", "files": files})
    print(f"[LIST] Sent {len(files)} file(s).")


def handle_upload(conn, req):
    safe_name = os.path.basename(str(req.get("filename", "")).strip())
    size = req.get("size")

    if not safe_name or safe_name in (".", ".."):
        send_json(conn, {"status": "ERROR", "message": "Invalid filename."})
        return
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        send_json(conn, {"status": "ERROR", "message": "Invalid file size."})
        return

    file_path = os.path.join(STORAGE_DIR, safe_name)
    send_json(conn, {"status": "READY"})
    print(f"[UPLOAD START] {safe_name} ({size} bytes)")

    remaining = size
    completed = False
    try:
        with open(file_path, "wb") as f:
            while remaining > 0:
                chunk = conn.recv(min(CHUNK_SIZE, remaining))
                if not chunk:
                    raise ConnectionError("Client disconnected mid-upload.")
                f.write(chunk)
                remaining -= len(chunk)
        completed = True
    finally:
        if not completed and os.path.exists(file_path):
            os.remove(file_path)

    send_json(conn, {"status": "OK", "message": f"'{safe_name}' uploaded successfully."})
    print(f"[UPLOAD DONE] Saved '{safe_name}' ({size} bytes)")


def handle_download(conn, req):
    safe_name = os.path.basename(str(req.get("filename", "")).strip())
    if not safe_name or safe_name in (".", ".."):
        send_json(conn, {"status": "ERROR", "message": "Invalid filename."})
        return

    file_path = os.path.join(STORAGE_DIR, safe_name)
    if not os.path.isfile(file_path):
        send_json(conn, {"status": "ERROR", "message": f"'{safe_name}' not found on server."})
        return

    file_size = os.path.getsize(file_path)
    send_json(conn, {
        "status": "OK",
        "filename": safe_name,
        "size": file_size,
    })
    print(f"[DOWNLOAD START] {safe_name} ({file_size} bytes)")

    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            conn.sendall(chunk)

    print(f"[DOWNLOAD DONE] Sent '{safe_name}' ({file_size} bytes)")


def handle_client(conn, addr):
    print(f"[Connected] Client joined from {addr[0]}:{addr[1]}")
    try:
        while True:
            line = recv_line(conn)
            if line is None:
                print(f"[Disconnected] {addr[0]}:{addr[1]} left.")
                break

            try:
                req = json.loads(line)
                if not isinstance(req, dict):
                    raise ValueError("Not a JSON object")
            except (json.JSONDecodeError, ValueError):
                send_json(conn, {"status": "ERROR", "message": "Invalid JSON format."})
                continue

            cmd = str(req.get("cmd", "")).upper().strip()

            if cmd == "LIST":
                handle_list(conn)
            elif cmd == "UPLOAD":
                handle_upload(conn, req)
            elif cmd == "DOWNLOAD":
                handle_download(conn, req)
            elif cmd == "QUIT":
                send_json(conn, {"status": "BYE", "message": "Goodbye!"})
                print(f"[Quit] {addr[0]}:{addr[1]} exited cleanly.")
                break
            else:
                send_json(conn, {"status": "ERROR", "message": f"Unknown command: {cmd}"})
    except (ConnectionError, OSError) as err:
        print(f"[Client Error] {addr[0]}:{addr[1]} disconnected ({err})")


with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((HOST, PORT))
    server.listen(5)
    server.settimeout(1.0)
    print(f"[VaultBox Server] Listening on {HOST}:{PORT} ...")
    print(f"[Storage Folder] {STORAGE_DIR}")
    print("Press Ctrl+C to stop.\n")

    try:
        while True:
            try:
                conn, addr = server.accept()
            except TimeoutError:
                continue
            with conn:
                handle_client(conn, addr)
    except KeyboardInterrupt:
        print("\n[VaultBox Server] Stopped cleanly.")