import json
import os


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
    return rel_path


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
