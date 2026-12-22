import hashlib
import json
import os
import socket
import threading
import time

HOST = "0.0.0.0"
PORT = 5022
CHUNK_SIZE = 65536      # 64 KB ek tukda
IDLE_TIMEOUT = 300      # 5 minute idle rahe to connection close
TRANSFER_TIMEOUT = 30   # file transfer ke dauran 30 sec wait

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STORAGE_DIR = os.path.join(BASE_DIR, "server_storage")
os.makedirs(STORAGE_DIR, exist_ok=True)

print_lock = threading.Lock()
file_lock = threading.Lock()


def safe_print(message):
    with print_lock:
        print(message, flush=True)


def recv_line(conn, max_bytes=65536):
    buffer = bytearray()
    while True:
        data = conn.recv(1)
        if not data:
            return None
        if data == b"\n":
            return buffer.decode("utf-8", errors="replace")
        buffer.extend(data)
        if len(buffer) > max_bytes:
            raise ValueError("Header exceeded maximum allowed size.")


def send_json(conn, obj):
    message = json.dumps(obj) + "\n"
    conn.sendall(message.encode("utf-8"))


def handle_list(conn, addr):
    files = []
    with file_lock:
        for name in sorted(os.listdir(STORAGE_DIR)):
            if name.endswith(".tmp"):
                continue
            full_path = os.path.join(STORAGE_DIR, name)
            if os.path.isfile(full_path):
                try:
                    files.append({
                        "name": name,
                        "size": os.path.getsize(full_path),
                    })
                except OSError:
                    continue
    send_json(conn, {"status": "OK", "files": files})
    safe_print(f"[LIST] Sent {len(files)} file(s) to {addr[0]}:{addr[1]}")


def handle_upload(conn, addr, req):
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

    tmp_name = f".{safe_name}.{threading.get_ident()}.{int(time.time() * 1000)}.tmp"
    tmp_path = os.path.join(STORAGE_DIR, tmp_name)
    final_path = os.path.join(STORAGE_DIR, safe_name)

    send_json(conn, {"status": "READY"})
    safe_print(f"[UPLOAD START] {safe_name} ({size} bytes) from {addr[0]}:{addr[1]}")

    hasher = hashlib.sha256()
    remaining = size
    completed = False

    try:
        conn.settimeout(TRANSFER_TIMEOUT)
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
        try:
            conn.settimeout(IDLE_TIMEOUT)
        except OSError:
            pass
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
        safe_print(f"[HASH MISMATCH] Rejected corrupt upload '{safe_name}' from {addr[0]}")
        return

    try:
        with file_lock:
            os.replace(tmp_path, final_path)
    except OSError as err:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        send_json(conn, {
            "status": "ERROR",
            "message": f"File is currently busy or cannot be saved: {err}",
        })
        return

    send_json(conn, {
        "status": "OK",
        "message": f"'{safe_name}' uploaded & SHA-256 verified.",
        "sha256": actual_hash,
    })
    safe_print(f"[UPLOAD VERIFIED] Saved '{safe_name}' (SHA-256: {actual_hash[:12]}...)")


def handle_download(conn, addr, req):
    safe_name = os.path.basename(str(req.get("filename", "")).strip())
    if not safe_name or safe_name in (".", "..") or safe_name.endswith(".tmp"):
        send_json(conn, {"status": "ERROR", "message": "Invalid filename."})
        return

    file_path = os.path.join(STORAGE_DIR, safe_name)
    if not os.path.isfile(file_path):
        send_json(conn, {"status": "ERROR", "message": f"'{safe_name}' not found on server."})
        return

    try:
        f = open(file_path, "rb")
    except OSError:
        send_json(conn, {"status": "ERROR", "message": f"Could not open '{safe_name}'."})
        return

    with f:
        try:
            file_size = os.fstat(f.fileno()).st_size
            hasher = hashlib.sha256()
            while True:
                chunk = f.read(CHUNK_SIZE)
                if not chunk:
                    break
                hasher.update(chunk)
            file_hash = hasher.hexdigest()
        except OSError:
            send_json(conn, {"status": "ERROR", "message": f"Could not read '{safe_name}'."})
            return

        send_json(conn, {
            "status": "OK",
            "filename": safe_name,
            "size": file_size,
            "sha256": file_hash,
        })
        safe_print(f"[DOWNLOAD START] {safe_name} ({file_size} bytes) -> {addr[0]}:{addr[1]}")

        f.seek(0)
        try:
            conn.settimeout(TRANSFER_TIMEOUT)
            while True:
                chunk = f.read(CHUNK_SIZE)
                if not chunk:
                    break
                conn.sendall(chunk)
        finally:
            try:
                conn.settimeout(IDLE_TIMEOUT)
            except OSError:
                pass

    safe_print(f"[DOWNLOAD DONE] Sent '{safe_name}' (SHA-256: {file_hash[:12]}...)")


def handle_client(conn, addr):
    safe_print(f"[Connected] {addr[0]}:{addr[1]}")
    try:
        with conn:
            conn.settimeout(IDLE_TIMEOUT)
            while True:
                line = recv_line(conn)
                if line is None:
                    safe_print(f"[Disconnected] {addr[0]}:{addr[1]} left.")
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
                    handle_list(conn, addr)
                elif cmd == "UPLOAD":
                    handle_upload(conn, addr, req)
                elif cmd == "DOWNLOAD":
                    handle_download(conn, addr, req)
                elif cmd == "QUIT":
                    send_json(conn, {"status": "BYE", "message": "Goodbye!"})
                    safe_print(f"[Quit] {addr[0]}:{addr[1]} exited cleanly.")
                    break
                else:
                    send_json(conn, {"status": "ERROR", "message": f"Unknown command: {cmd}"})
    except (ConnectionError, OSError) as err:
        safe_print(f"[Disconnected safely] {addr[0]}:{addr[1]} ({type(err).__name__})")
    except ValueError as err:
        safe_print(f"[Bad Request] {addr[0]}:{addr[1]} ({err})")


def main():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((HOST, PORT))
        server.listen(10)
        server.settimeout(1.0)
        safe_print(f"[VaultBox Server] Listening on {HOST}:{PORT} ...")
        safe_print(f"[Storage Folder] {STORAGE_DIR}")
        safe_print("Press Ctrl+C to stop.\n")

        try:
            while True:
                try:
                    conn, addr = server.accept()
                except TimeoutError:
                    continue
                worker = threading.Thread(
                    target=handle_client, args=(conn, addr), daemon=True
                )
                worker.start()
        except KeyboardInterrupt:
            safe_print("\n[VaultBox Server] Stopped cleanly.")


if __name__ == "__main__":
    main()