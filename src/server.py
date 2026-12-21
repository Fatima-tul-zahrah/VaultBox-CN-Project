import socket

HOST = "0.0.0.0"
PORT = 5022

with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((HOST, PORT))
    server.listen(5)
    print(f"[VaultBox Server] Listening on {HOST}:{PORT} ...")

    while True:
        conn, addr = server.accept()
        with conn:
            print(f"[Connected] Client joined from {addr}")
            data = conn.recv(1024)
            if not data:
                print(f"[Disconnected] {addr} closed connection.")
                continue

            message = data.decode("utf-8", errors="replace")
            print(f"[Received from {addr[0]}] {message}")

            reply = f"Server received: {message}"
            conn.sendall(reply.encode("utf-8"))