import socket

PORT = 5022

server_ip = input("Enter Server IP (Enter for 127.0.0.1): ").strip()
if not server_ip:
    server_ip = "127.0.0.1"

message = input("Type a test message for VaultBox Server: ").strip()
if not message:
    message = "Hello from VaultBox Client!"

try:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        client.settimeout(5)
        client.connect((server_ip, PORT))
        client.sendall(message.encode("utf-8"))

        reply = client.recv(1024).decode("utf-8", errors="replace")
        print(f"[Server Reply] {reply}")

except ConnectionRefusedError:
    print("[Error] Server is offline or blocking port 5022.")
except TimeoutError:
    print("[Error] Connection timed out. Check IP, Wi-Fi, and Firewall.")
except OSError as e:
    print(f"[Error] Network error: {e}")