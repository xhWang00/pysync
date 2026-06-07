import json
import os
import struct
import sys


def check_path_safe(base_dir: str, rel_path: str) -> str:
    if os.path.isabs(rel_path):
        raise ValueError(f"Path escape attempt: {rel_path}")
    normalized = os.path.normpath(rel_path)
    if normalized == ".." or normalized.startswith("../"):
        raise ValueError(f"Path escape attempt: {rel_path}")
    resolved = os.path.realpath(os.path.join(base_dir, normalized))
    base_resolved = os.path.realpath(base_dir)
    if not resolved.startswith(base_resolved + os.sep) and resolved != base_resolved:
        raise ValueError(f"Path escape attempt: {rel_path}")
    return normalized


def scan_directory(dir_path: str) -> list[dict]:
    files = []
    for root, dirs, filenames in os.walk(dir_path):
        for filename in sorted(filenames):
            filepath = os.path.join(root, filename)
            if os.path.islink(filepath):
                continue
            rel_path = os.path.relpath(filepath, dir_path)
            try:
                mtime = os.path.getmtime(filepath)
            except OSError:
                continue
            files.append({"path": rel_path, "mtime": mtime})
    return files


def build_manifest(files: list[dict]) -> bytes:
    return json.dumps(files).encode("utf-8")


def compute_diff(server_files: list[dict], client_manifest: list[dict]) -> dict:
    server_map = {f["path"]: f["mtime"] for f in server_files}
    client_map = {f["path"]: f["mtime"] for f in client_manifest}
    all_paths = sorted(set(server_map) | set(client_map))

    send_to_client = []
    request_from_client = []

    for path in all_paths:
        s_mtime = server_map.get(path)
        c_mtime = client_map.get(path)

        if s_mtime is None:
            request_from_client.append({"path": path, "mtime": c_mtime})
        elif c_mtime is None:
            send_to_client.append({"path": path, "mtime": s_mtime})
        elif int(s_mtime) != int(c_mtime):
            if s_mtime > c_mtime:
                send_to_client.append({"path": path, "mtime": s_mtime})
            else:
                request_from_client.append({"path": path, "mtime": c_mtime})

    return {"send_to_client": send_to_client, "request_from_client": request_from_client}


def recv_exact(sock, n: int) -> bytes | None:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


def send_frame(sock, data: bytes):
    sock.sendall(struct.pack(">Q", len(data)))
    sock.sendall(data)


def recv_frame(sock) -> bytes | None:
    raw = recv_exact(sock, 8)
    if raw is None:
        return None
    length = struct.unpack(">Q", raw)[0]
    if length == 0:
        return None
    return recv_exact(sock, length)


def send_file_frame(sock, base_dir: str, file_entry: dict) -> bool:
    safe_path = check_path_safe(base_dir, file_entry["path"])
    file_path = os.path.join(base_dir, safe_path)
    try:
        with open(file_path, "rb") as f:
            file_data = f.read()
    except OSError:
        sock.sendall(struct.pack(">Q", 0))
        print(f"skip {file_entry['path']}", file=sys.stderr)
        return False

    header = json.dumps({"path": file_entry["path"], "mtime": file_entry["mtime"]}).encode()
    total_length = len(header) + len(file_data)

    sock.sendall(struct.pack(">Q", total_length))
    sock.sendall(struct.pack(">Q", len(header)))
    sock.sendall(header)
    sock.sendall(file_data)
    print(f"send {file_entry['path']}")
    return True


def send_end_phase(sock):
    header = json.dumps({"path": "", "mtime": 0}).encode()
    sock.sendall(struct.pack(">Q", len(header)))
    sock.sendall(struct.pack(">Q", len(header)))
    sock.sendall(header)


def recv_file_frame(sock, base_dir: str) -> dict | None:
    raw = recv_exact(sock, 8)
    if raw is None:
        return None
    total_length = struct.unpack(">Q", raw)[0]
    if total_length == 0:
        return {"skipped": True}

    raw = recv_exact(sock, 8)
    if raw is None:
        return None
    header_length = struct.unpack(">Q", raw)[0]

    if header_length > total_length:
        return None

    header_json = recv_exact(sock, header_length)
    if header_json is None:
        return None

    try:
        header = json.loads(header_json)
    except json.JSONDecodeError:
        return None

    if header.get("path") == "":
        remaining = total_length - header_length
        if remaining > 0:
            recv_exact(sock, remaining)
        return None

    safe_path = check_path_safe(base_dir, header["path"])

    remaining = total_length - header_length
    file_data = recv_exact(sock, remaining)
    if file_data is None:
        return None

    full_path = os.path.join(base_dir, safe_path)
    os.makedirs(os.path.dirname(full_path), exist_ok=True)
    try:
        with open(full_path, "wb") as f:
            f.write(file_data)
        os.utime(full_path, (header["mtime"], header["mtime"]))
    except OSError:
        print(f"skip {header['path']}", file=sys.stderr)
        return {"skipped": True}

    print(f"recv {header['path']}")
    return header
