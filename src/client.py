import hashlib
import json
import os
import socket
import time

PORT = 5022
CHUNK_SIZE = 65536  # 64 KB ek tukda

BASE_DIR = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
DOWNLOAD_DIR = os.path.join(BASE_DIR, "downloads")
os.makedirs(DOWNLOAD_DIR, exist_ok=True)


def recv_line(sock):
    buffer = bytearray()
    while True:
        data = sock.recv(1)
        if not data:
            return None
        if data == b"\n":
            return buffer.decode("utf-8", errors="replace")
        buffer.extend(data)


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
        return clean
    inside_src = os.path.join(BASE_DIR, clean)
    if os.path.isfile(inside_src):
        return inside_src
    return ""


def do_list(sock):
    send_json(sock, {"cmd": "LIST"})
    line = recv_line(sock)
    if line is None:
        print("[Error] Server closed connection.")
        return False
    resp = json.loads(line)
    files = resp.get("files", [])
    if not files:
        print("\n[Server Files] Folder is empty.")
    else:
        print("\n--- Files on Server ---")
        for i, item in enumerate(files, start=1):
            print(f"{i}. {item['name']} ({format_size(item['size'])})")
        print("-----------------------")
    return True


def do_upload(sock):
    name_input = input("Enter file name (e.g. demo.txt) or full path: ")
    filepath = find_file(name_input)
    if not filepath:
        print("[Error] File not found on this device. Try option 4 to make demo.txt first.")
        return True

    filename = os.path.basename(filepath)
    file_size = os.path.getsize(filepath)
    file_hash = sha256_file(filepath)

    send_json(sock, {
        "cmd": "UPLOAD",
        "filename": filename,
        "size": file_size,
        "sha256": file_hash,
    })

    line = recv_line(sock)
    if line is None:
        print("[Error] Server closed connection.")
        return False
    resp = json.loads(line)
    if resp.get("status") != "READY":
        print(f"[Error] {resp.get('message', 'Upload rejected.')}")
        return True

    sent = 0
    start_time = time.time()
    with open(filepath, "rb") as f:
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            sock.sendall(chunk)
            sent += len(chunk)
            show_progress("Upload  ", sent, file_size, start_time)
    if file_size == 0:
        show_progress("Upload  ", 0, 0, start_time)
    print()

    done_line = recv_line(sock)
    if done_line is None:
        print("[Error] Server closed connection before confirmation.")
        return False
    done_resp = json.loads(done_line)
    if done_resp.get("status") == "OK":
        print(f"[Server] {done_resp.get('message')} (SHA-256: {file_hash[:12]}...)")
    else:
        print(f"[Rejected] {done_resp.get('message', 'Upload failed.')}")
    return True


def do_download(sock):
    filename = input("Enter file name to download from server: ").strip()
    if not filename:
        print("[Error] Filename cannot be empty.")
        return True

    send_json(sock, {"cmd": "DOWNLOAD", "filename": filename})
    line = recv_line(sock)
    if line is None:
        print("[Error] Server closed connection.")
        return False
    resp = json.loads(line)
    if resp.get("status") != "OK":
        print(f"[Error] {resp.get('message', 'Download failed.')}")
        return True

    safe_name = os.path.basename(resp["filename"])
    file_size = resp["size"]
    expected_hash = str(resp.get("sha256", "")).strip().lower()
    if not expected_hash:
        print("[Error] Server did not send SHA-256 hash.")
        return True

    tmp_path = os.path.join(DOWNLOAD_DIR, f".{safe_name}.tmp")
    save_path = os.path.join(DOWNLOAD_DIR, safe_name)

    hasher = hashlib.sha256()
    received = 0
    remaining = file_size
    start_time = time.time()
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
                show_progress("Download", received, file_size, start_time)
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
        return True

    os.replace(tmp_path, save_path)
    print(f"[Saved & Verified] {save_path} (SHA-256: {actual_hash[:12]}...)")
    return True


def make_demo_file():
    demo_path = os.path.join(BASE_DIR, "demo.txt")
    with open(demo_path, "w", encoding="utf-8") as f:
        f.write("VaultBox CN Lab Test - Port 5022 - Chunked TCP Transfer\n" * 20)
    print(f"[Created] demo.txt ready at: {demo_path}")


def main():
    server_ip = input("Enter Server IP (Enter for 127.0.0.1): ").strip() or "127.0.0.1"

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(5)
            sock.connect((server_ip, PORT))
            sock.settimeout(30)
            print(f"[Connected] VaultBox Server at {server_ip}:{PORT}")

            while True:
                print("\n--- VaultBox Menu ---")
                print("1. LIST      (server files dekho)")
                print("2. UPLOAD    (file server par bhejo)")
                print("3. DOWNLOAD  (file server se mangwao)")
                print("4. MAKE_DEMO (test ke liye demo.txt banao)")
                print("5. QUIT      (exit)")
                choice = input("Choose (1-5): ").strip()

                if choice == "1":
                    if not do_list(sock):
                        break
                elif choice == "2":
                    if not do_upload(sock):
                        break
                elif choice == "3":
                    if not do_download(sock):
                        break
                elif choice == "4":
                    make_demo_file()
                elif choice == "5":
                    send_json(sock, {"cmd": "QUIT"})
                    bye_line = recv_line(sock)
                    if bye_line:
                        print(f"[Server] {json.loads(bye_line).get('message', 'Bye')}")
                    break
                else:
                    print("[Error] Please enter a number from 1 to 5.")

    except ConnectionRefusedError:
        print("[Error] Server is offline or blocking port 5022.")
    except TimeoutError:
        print("[Error] Connection timed out. Check Server IP, Wi-Fi, and Firewall.")
    except (ConnectionError, OSError, json.JSONDecodeError) as err:
        print(f"[Error] Connection issue: {err}")


if __name__ == "__main__":
    main()