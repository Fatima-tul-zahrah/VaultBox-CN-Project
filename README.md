
# VaultBox — TCP File Transfer Project (X = 22)

Custom client-server file transfer app built in Python (standard library only).

- **Parameters:** Network `10.22.0.0/16` | BGP AS `65022` | ISP AS `100` | Port `5022`
- **Features:** `LIST`, chunked `UPLOAD`/`DOWNLOAD` (64 KB), `SHA-256` verification (`.tmp` + `os.replace`), multi-client `threading`, offline retry queue (`src/pending_queue/pending.json`).
- **Run Server:** `python src/server.py`
- **Run Client:** `python src/client.py` (press Enter for `127.0.0.1`, or enter server IPv4)
- **Wireshark:** `wireshark/vaultbox_capture.pcapng` (23 packets, port `5022`: handshake + `UPLOAD` + `LIST` + `QUIT` + teardown) + 3 screenshots.
