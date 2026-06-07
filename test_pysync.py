import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import socket


SERVER_SCRIPT = os.path.join(os.path.dirname(__file__), "server.py")
CLIENT_SCRIPT = os.path.join(os.path.dirname(__file__), "client.py")


def _pick_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]


def _write_file(path, content=b""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(content)


def _set_mtime(path, mtime):
    os.utime(path, (mtime, mtime))


def _read_file(path):
    with open(path, "rb") as f:
        return f.read()


def _run_server(dir_path, port, timeout=10):
    return subprocess.Popen(
        [sys.executable, SERVER_SCRIPT, "--dir", dir_path, "--port", str(port), "--timeout", str(timeout)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )


def _run_client(dir_path, host, port, timeout=10):
    return subprocess.run(
        [sys.executable, CLIENT_SCRIPT, "--dir", dir_path, "--host", host, "--port", str(port),
         "--timeout", str(timeout)],
        capture_output=True, timeout=timeout + 5,
    )


def _sync_once(server_dir, client_dir, port):
    proc = _run_server(server_dir, port)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return None, proc
        time.sleep(0.05)
    result = _run_client(client_dir, "127.0.0.1", port)
    proc.wait(timeout=5)
    return result, proc


class TestPySync:
    def test_new_files_on_each_side(self):
        port = _pick_port()
        with tempfile.TemporaryDirectory() as server_dir, tempfile.TemporaryDirectory() as client_dir:
            _write_file(os.path.join(server_dir, "server_only.txt"), b"from server")
            _write_file(os.path.join(client_dir, "client_only.txt"), b"from client")

            result, proc = _sync_once(server_dir, client_dir, port)
            assert result is not None, f"server died: {proc.stderr.read().decode()}"
            assert result.returncode == 0, f"client failed: {result.stderr.decode()}"

            assert os.path.exists(os.path.join(client_dir, "server_only.txt"))
            assert os.path.exists(os.path.join(server_dir, "client_only.txt"))
            assert _read_file(os.path.join(client_dir, "server_only.txt")) == b"from server"
            assert _read_file(os.path.join(server_dir, "client_only.txt")) == b"from client"

    def test_conflict_newer_wins(self):
        port = _pick_port()
        with tempfile.TemporaryDirectory() as server_dir, tempfile.TemporaryDirectory() as client_dir:
            _write_file(os.path.join(server_dir, "shared.txt"), b"older")
            _write_file(os.path.join(client_dir, "shared.txt"), b"newer")
            _set_mtime(os.path.join(server_dir, "shared.txt"), 100)
            _set_mtime(os.path.join(client_dir, "shared.txt"), 200)

            result, proc = _sync_once(server_dir, client_dir, port)
            assert result is not None
            assert result.returncode == 0

            assert _read_file(os.path.join(server_dir, "shared.txt")) == b"newer"
            assert _read_file(os.path.join(client_dir, "shared.txt")) == b"newer"

    def test_identical_files_skipped(self):
        port = _pick_port()
        with tempfile.TemporaryDirectory() as server_dir, tempfile.TemporaryDirectory() as client_dir:
            _write_file(os.path.join(server_dir, "same.txt"), b"content")
            _write_file(os.path.join(client_dir, "same.txt"), b"content")
            _set_mtime(os.path.join(server_dir, "same.txt"), 100)
            _set_mtime(os.path.join(client_dir, "same.txt"), 100)

            result, proc = _sync_once(server_dir, client_dir, port)
            assert result is not None
            assert result.returncode == 0

            stdout = result.stdout.decode()
            assert "same.txt" not in stdout

    def test_missing_source_file_handled(self):
        port = _pick_port()
        with tempfile.TemporaryDirectory() as server_dir, tempfile.TemporaryDirectory() as client_dir:
            _write_file(os.path.join(server_dir, "normal.txt"), b"server file")
            _write_file(os.path.join(server_dir, "bad.txt"), b"original")
            _write_file(os.path.join(client_dir, "bad.txt"), b"original")
            os.chmod(os.path.join(client_dir, "bad.txt"), 0o000)

            result, proc = _sync_once(server_dir, client_dir, port)
            assert result is not None
            assert result.returncode == 0

            assert os.path.exists(os.path.join(client_dir, "normal.txt"))

    def test_hidden_files_synced(self):
        port = _pick_port()
        with tempfile.TemporaryDirectory() as server_dir, tempfile.TemporaryDirectory() as client_dir:
            _write_file(os.path.join(server_dir, ".hidden"), b"secret")

            result, proc = _sync_once(server_dir, client_dir, port)
            assert result is not None
            assert result.returncode == 0

            assert os.path.exists(os.path.join(client_dir, ".hidden"))
            assert _read_file(os.path.join(client_dir, ".hidden")) == b"secret"

    def test_path_escape_rejected(self):
        port = _pick_port()
        with tempfile.TemporaryDirectory() as server_dir, tempfile.TemporaryDirectory() as client_dir:
            _write_file(os.path.join(server_dir, "safe.txt"), b"ok")

            server_proc = _run_server(server_dir, port)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if server_proc.poll() is not None:
                    break
                try:
                    s = socket.create_connection(("127.0.0.1", port), timeout=0.1)
                    s.close()
                    break
                except (ConnectionRefusedError, OSError, socket.timeout):
                    time.sleep(0.05)

            assert server_proc.poll() is None, "server died before test"

            malicious = json.dumps([{"path": "../escape.txt", "mtime": 1.0}]).encode()
            s = socket.create_connection(("127.0.0.1", port), timeout=2)
            s.sendall(struct.pack(">Q", len(malicious)))
            s.sendall(malicious)
            s.close()

            server_proc.wait(timeout=5)
            stderr = server_proc.stderr.read().decode()
            assert "Path escape" in stderr or server_proc.returncode != 0

            assert not os.path.exists(os.path.join(server_dir, "../escape.txt"))

    def test_timeout_on_unreachable_host(self):
        port = _pick_port()
        with tempfile.TemporaryDirectory() as client_dir:
            result = subprocess.run(
                [sys.executable, CLIENT_SCRIPT, "--dir", client_dir, "--host", "203.0.113.1",
                 "--port", str(port), "--timeout", "2"],
                capture_output=True, timeout=10,
            )
            assert result.returncode == 1
            assert "connection failed" in result.stderr.decode().lower()


class TestPySyncStdout:
    def test_stdout_shows_transfers(self):
        port = _pick_port()
        with tempfile.TemporaryDirectory() as server_dir, tempfile.TemporaryDirectory() as client_dir:
            _write_file(os.path.join(server_dir, "to_client.txt"), b"data")
            _write_file(os.path.join(client_dir, "to_server.txt"), b"data2")

            result, proc = _sync_once(server_dir, client_dir, port)
            assert result is not None
            assert result.returncode == 0

            stdout = result.stdout.decode()
            assert "send" in stdout or "recv" in stdout
