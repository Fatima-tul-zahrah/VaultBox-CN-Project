import hashlib
import json
import os
import socket
import time

PORT = 5022
CHUNK_SIZE = 65536      # 64 KB ek tukda
CONNECT_TIMEOUT = 5     # offline server jaldi pakadne ke liye
TRANSFER_TIMEOUT = 30   # active transfer ka timeout

BASE_DIR = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
DOWNLOAD_DIR = os.path.join(BASE_DIR, "downloads")
QUEUE_DIR = os.path.join(BASE_DIR, "pending_queue")
QUEUE_FILE = os.path.join(QUEUE_DIR, "pending.json")

os.makedirs(DOWNLOAD_DIR, exist_ok=True)
os.makedirs(QUEUE_DIR, exist_ok=True)


def recv_line(sock, max_bytes=65536):
    buffer = bytearray()
    while True:
        data = sock.recv(1)
        if not data:
            return None
        if data == b"\n":
            return buffer.decode("utf-8", errors="replace")
        buffer.extend(data)
        if len(buffer) > max_bytes:
            raise ValueError("Server header exceeded maximum allowed size.")


def send_json(sock, obj):
    message = json.dumps(obj) + "\n"
    sock.sendall(message.encode("utf-8"))


def sha256_file(filepath):
    hasher = hashlib.sha256()
    with open(filepath, "rb") as f:
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def format_size(size_bytes):
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def show_progress(label, done, total, start_time):
    elapsed = max(time.time() - start_time, 0.001)
    speed_mb = (done / (1024 * 1024)) / elapsed
    if total == 0:
        print(f"\r{label} [####################] 100.0% (0 B)", end="", flush=True)
        return
    pct = (done / total) * 100
    filled = int(20 * done // total)
    bar = "#" * filled + "-" * (20 - filled)
    print(
        f"\r{label} [{bar}] {pct:5.1f}% ({format_size(done)}/{format_size(total)}) {speed_mb:.2f} MB/s",
        end="",
        flush=True,
    )


def find_file(user_input):
    clean = user_input.strip().strip('"').strip("'")
    if not clean:
        return ""
    if os.path.isfile(clean):
        return os.path.abspath(clean)
    inside_src = os.path.join(BASE_DIR, clean)
    if os.path.isfile(inside_src):
        return os.path.abspath(inside_src)
    return ""


def load_queue():
    if not os.path.isfile(QUEUE_FILE):
        return []
    try:
        with open(QUEUE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def save_queue(items):
    with open(QUEUE_FILE, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2)


def add_to_queue(filepath):
    abs_path = os.path.abspath(filepath)
    items = load_queue()
    if any(item.get("filepath") == abs_path for item in items):
        print(f"[Queue] '{os.path.basename(abs_path)}' pehle se pending queue mein saved hai.")
        return
    items.append({
        "filename": os.path.basename(abs_path),
        "filepath": abs_path,
        "queued_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    })
    save_queue(items)
    print(f"[Queue] Server offline — '{os.path.basename(abs_path)}' pending_queue/pending.json mein save ho gayi.")
    print("        Jab server on ho to option 4 (RETRY) dabana.")


def connect_to_server(server_ip):
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(CONNECT_TIMEOUT)
        sock.connect((server_ip, PORT))
        sock.settimeout(TRANSFER_TIMEOUT)
        print(f"[Connected] VaultBox Server at {server_ip}:{PORT}")
        return sock
    except ConnectionRefusedError:
        print("[Offline] Server band hai ya port 5022 block hai.")
    except TimeoutError:
        print("[Offline] Connection timed out. Server IP, Wi-Fi aur Firewall check karo.")
    except OSError as err:
        print(f"[Offline] Network error: {err}")
    if sock:
        sock.close()
    return None


def close_socket(sock):
    if sock:
        try:
            sock.close()
        except OSError:
            pass


def do_list(sock):
    send_json(sock, {"cmd": "LIST"})
    line = recv_line(sock)
    if line is None:
        raise ConnectionError("Server closed connection.")
    resp = json.loads(line)
    if resp.get("status") != "OK":
        print(f"[Error] {resp.get('message', 'LIST failed.')}")
        return
    files = resp.get("files", [])
    if not files:
        print("\n[Server Files] Folder is empty.")
        return
    print("\n--- Files on Server ---")
    for i, item in enumerate(files, start=1):
        print(f"{i}. {item['name']} ({format_size(item['size'])})")
    print("-----------------------")


def do_upload(sock, filepath):
    try:
        file_size = os.path.getsize(filepath)
        file_hash = sha256_file(filepath)
    except FileNotFoundError:
        print(f"[Error] Local file not found: {filepath}")
        return "MISSING"

    filename = os.path.basename(filepath)
    send_json(sock, {
        "cmd": "UPLOAD",
        "filename": filename,
        "size": file_size,
        "sha256": file_hash,
    })

    line = recv_line(sock)
    if line is None:
        raise ConnectionError("Server closed connection before READY.")
    resp = json.loads(line)
    if resp.get("status") != "READY":
        print(f"[Error] {resp.get('message', 'Upload rejected.')}")
        return "REJECTED"

    sent = 0
    start_time = time.time()
    last_update = 0.0
    with open(filepath, "rb") as f:
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            sock.sendall(chunk)
            sent += len(chunk)
            now = time.time()
            if now - last_update >= 0.05 or sent == file_size:
                show_progress("Upload  ", sent, file_size, start_time)
                last_update = now

    if file_size == 0:
        show_progress("Upload  ", 0, 0, start_time)
    print()

    done_line = recv_line(sock)
    if done_line is None:
        raise ConnectionError("Server closed connection before confirmation.")
    done_resp = json.loads(done_line)
    if done_resp.get("status") == "OK":
        print(f"[Server] {done_resp.get('message')} (SHA-256: {file_hash[:12]}...)")
        return "OK"
    print(f"[Rejected] {done_resp.get('message', 'Upload failed.')}")
    return "REJECTED"


def do_download(sock, filename):
    safe_name = os.path.basename(filename.strip())
    if not safe_name:
        print("[Error] Filename cannot be empty.")
        return

    send_json(sock, {"cmd": "DOWNLOAD", "filename": safe_name})
    line = recv_line(sock)
    if line is None:
        raise ConnectionError("Server closed connection.")
    resp = json.loads(line)
    if resp.get("status") != "OK":
        print(f"[Error] {resp.get('message', 'Download failed.')}")
        return

    final_name = os.path.basename(resp["filename"])
    file_size = resp["size"]
    expected_hash = str(resp.get("sha256", "")).strip().lower()
    if not expected_hash:
        print("[Error] Server did not send SHA-256 hash.")
        return

    tmp_path = os.path.join(DOWNLOAD_DIR, f".{final_name}.tmp")
    save_path = os.path.join(DOWNLOAD_DIR, final_name)

    hasher = hashlib.sha256()
    received = 0
    remaining = file_size
    start_time = time.time()
    last_update = 0.0
    completed = False
    try:
        with open(tmp_path, "wb") as f:
            while remaining > 0:
                chunk = sock.recv(min(CHUNK_SIZE, remaining))
                if not chunk:
                    raise ConnectionError("Server disconnected mid-download.")
                f.write(chunk)
                hasher.update(chunk)
                received += len(chunk)
                remaining -= len(chunk)
                now = time.time()
                if now - last_update >= 0.05 or remaining == 0:
                    show_progress("Download", received, file_size, start_time)
                    last_update = now
        completed = True
    finally:
        if not completed and os.path.exists(tmp_path):
            os.remove(tmp_path)

    if file_size == 0:
        show_progress("Download", 0, 0, start_time)
    print()

    actual_hash = hasher.hexdigest()
    if actual_hash != expected_hash:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        print("[Rejected] SHA-256 mismatch! Corrupt download deleted.")
        return

    os.replace(tmp_path, save_path)
    print(f"[Saved & Verified] {save_path} (SHA-256: {actual_hash[:12]}...)")


def make_demo_file():
    choice = input("Enter dabao demo.txt ke liye, ya '1' likho test_1mb.bin (1 MB) ke liye: ").strip()
    if choice == "1":
        path = os.path.join(BASE_DIR, "test_1mb.bin")
        with open(path, "wb") as f:
            for _ in range(16):
                f.write(os.urandom(CHUNK_SIZE))
        print(f"[Created] 1 MB test file ready at: {path}")
    else:
        path = os.path.join(BASE_DIR, "demo.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("VaultBox CN Lab Test - Port 5022 - Chunked TCP Transfer\n" * 20)
        print(f"[Created] demo.txt ready at: {path}")


def main():
    print("=== VaultBox TCP Client (Port 5022) ===")
    server_ip = input("Enter Server IP (Enter for 127.0.0.1): ").strip() or "127.0.0.1"
    sock = connect_to_server(server_ip)
    if sock is None:
        print("[Mode] Offline Mode mein khula hai — option 2 se files queue mein save kar sakti ho.")

    while True:
        q_count = len(load_queue())
        status = "ONLINE" if sock else "OFFLINE"
        print(f"\n--- VaultBox Menu [{status} | Pending Queue: {q_count}] ---")
        print("1. LIST      (server files dekho)")
        print("2. UPLOAD    (file bhejo, offline ho to queue mein save)")
        print("3. DOWNLOAD  (file server se mangwao)")
        print("4. RETRY     (offline saved files dubara bhejo)")
        print("5. MAKE_DEMO (demo.txt ya test_1mb.bin banao)")
        print("6. QUIT      (exit)")
        choice = input("Choose (1-6): ").strip()

        if choice == "1":
            if sock is None:
                sock = connect_to_server(server_ip)
            if sock is None:
                continue
            try:
                do_list(sock)
            except (ConnectionError, OSError, ValueError, json.JSONDecodeError) as err:
                print(f"[Error] Connection lost: {err}")
                close_socket(sock)
                sock = None

        elif choice == "2":
            name_input = input("Enter file name (e.g. demo.txt) or full path: ")
            filepath = find_file(name_input)
            if not filepath:
                print("[Error] File not found on this device. Press 5 to make demo.txt first.")
                continue
            if sock is None:
                sock = connect_to_server(server_ip)
            if sock is None:
                add_to_queue(filepath)
                continue
            try:
                do_upload(sock, filepath)
            except (ConnectionError, OSError, ValueError, json.JSONDecodeError) as err:
                print(f"\n[Error] Upload interrupted ({err}).")
                close_socket(sock)
                sock = None
                add_to_queue(filepath)

        elif choice == "3":
            filename = input("Enter file name to download from server: ").strip()
            if not filename:
                print("[Error] Filename cannot be empty.")
                continue
            if sock is None:
                sock = connect_to_server(server_ip)
            if sock is None:
                continue
            try:
                do_download(sock, filename)
            except (ConnectionError, OSError, ValueError, json.JSONDecodeError) as err:
                print(f"\n[Error] Download interrupted ({err}).")
                close_socket(sock)
                sock = None

        elif choice == "4":
            items = load_queue()
            if not items:
                print("[Queue] Pending queue khaali hai.")
                continue
            if sock is None:
                sock = connect_to_server(server_ip)
            if sock is None:
                print("[Queue] Server abhi bhi offline hai — files safe rakhi hain.")
                continue

            remaining = []
            for idx, item in enumerate(items):
                fp = item.get("filepath", "")
                if not os.path.isfile(fp):
                    print(f"[Queue] Missing file list se hata di: {fp}")
                    continue
                print(f"[Queue] Retrying '{item.get('filename')}'...")
                try:
                    result = do_upload(sock, fp)
                except (ConnectionError, OSError, ValueError, json.JSONDecodeError) as err:
                    print(f"\n[Error] Retry ruk gaya ({err}). Baqi files queue mein safe hain.")
                    close_socket(sock)
                    sock = None
                    remaining.extend(items[idx:])
                    break
                if result == "REJECTED":
                    remaining.append(item)
            save_queue(remaining)
            print(f"[Queue] Done. Pending remaining: {len(remaining)}")

        elif choice == "5":
            make_demo_file()

        elif choice == "6":
            if sock:
                try:
                    send_json(sock, {"cmd": "QUIT"})
                    bye_line = recv_line(sock)
                    if bye_line:
                        print(f"[Server] {json.loads(bye_line).get('message', 'Bye')}")
                except (ConnectionError, OSError, ValueError, json.JSONDecodeError):
                    pass
                close_socket(sock)
            print("[Exited] Client closed cleanly.")
            break

        else:
            print("[Error] Please enter a number from 1 to 6.")


if __name__ == "__main__":
    main()