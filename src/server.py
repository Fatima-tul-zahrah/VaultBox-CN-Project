import hashlib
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
        if name.endswith(".tmp"):
            continue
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
    expected_hash = str(req.get("sha256", "")).strip().lower()

    if not safe_name or safe_name in (".", "..") or safe_name.endswith(".tmp"):
        send_json(conn, {"status": "ERROR", "message": "Invalid filename."})
        return
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        send_json(conn, {"status": "ERROR", "message": "Invalid file size."})
        return
    if not expected_hash:
        send_json(conn, {"status": "ERROR", "message": "Missing SHA-256 hash."})
        return

    tmp_path = os.path.join(STORAGE_DIR, f".{safe_name}.tmp")
    final_path = os.path.join(STORAGE_DIR, safe_name)

    send_json(conn, {"status": "READY"})
    print(f"[UPLOAD START] {safe_name} ({size} bytes)")

    hasher = hashlib.sha256()
    remaining = size
    completed = False
    try:
        with open(tmp_path, "wb") as f:
            while remaining > 0:
                chunk = conn.recv(min(CHUNK_SIZE, remaining))
                if not chunk:
                    raise ConnectionError("Client disconnected mid-upload.")
                f.write(chunk)
                hasher.update(chunk)
                remaining -= len(chunk)
        completed = True
    finally:
        if not completed and os.path.exists(tmp_path):
            os.remove(tmp_path)

    actual_hash = hasher.hexdigest()
    if actual_hash != expected_hash:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        send_json(conn, {
            "status": "ERROR",
            "code": "HASH_MISMATCH",
            "message": "SHA-256 mismatch! File rejected and deleted.",
        })
        print(f"[HASH MISMATCH] Rejected corrupt upload '{safe_name}'.")
        return

    try:
        os.replace(tmp_path, final_path)
    except OSError as err:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        send_json(conn, {"status": "ERROR", "message": f"Could not save file: {err}"})
        return

    send_json(conn, {
        "status": "OK",
        "message": f"'{safe_name}' uploaded & SHA-256 verified.",
        "sha256": actual_hash,
    })
    print(f"[UPLOAD VERIFIED] Saved '{safe_name}' (SHA-256: {actual_hash[:12]}...)")


def handle_download(conn, req):
    safe_name = os.path.basename(str(req.get("filename", "")).strip())
    if not safe_name or safe_name in (".", "..") or safe_name.endswith(".tmp"):
        send_json(conn, {"status": "ERROR", "message": "Invalid filename."})
        return

    file_path = os.path.join(STORAGE_DIR, safe_name)
    if not os.path.isfile(file_path):
        send_json(conn, {"status": "ERROR", "message": f"'{safe_name}' not found on server."})
        return

    with open(file_path, "rb") as f:
        file_size = os.fstat(f.fileno()).st_size
        hasher = hashlib.sha256()
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
        file_hash = hasher.hexdigest()

        send_json(conn, {
            "status": "OK",
            "filename": safe_name,
            "size": file_size,
            "sha256": file_hash,
        })
        print(f"[DOWNLOAD START] {safe_name} ({file_size} bytes)")

        f.seek(0)
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            conn.sendall(chunk)

    print(f"[DOWNLOAD DONE] Sent '{safe_name}' (SHA-256: {file_hash[:12]}...)")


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