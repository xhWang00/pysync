import os
import json
import tempfile
import struct
import socket
import threading
import pytest
from sync import check_path_safe, scan_directory, build_manifest, compute_diff, send_frame, recv_frame, send_end_phase, send_file_frame, recv_file_frame


class TestCheckPathSafe:
    def test_valid_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = check_path_safe(tmp, "foo/bar.txt")
            assert result == "foo/bar.txt"

    def test_dotdot_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with pytest.raises(ValueError, match="Path escape"):
                check_path_safe(tmp, "../etc/passwd")

    def test_abs_path_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with pytest.raises(ValueError, match="Path escape"):
                check_path_safe(tmp, "/etc/passwd")

    def test_dotdot_prefix_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = check_path_safe(tmp, "..something")
            assert result == "..something"

    def test_symlink_escape_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            link_dir = os.path.join(tmp, "link")
            os.mkdir(link_dir)
            target = "/etc"
            os.symlink(target, os.path.join(link_dir, "escape"))
            rel = "link/escape/passwd"
            with pytest.raises(ValueError, match="Path escape"):
                check_path_safe(tmp, rel)


class TestScanDirectory:
    def test_returns_file_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "sub"))
            open(os.path.join(tmp, "a.txt"), "w").close()
            open(os.path.join(tmp, "sub", "b.txt"), "w").close()
            files = scan_directory(tmp)
            paths = {f["path"] for f in files}
            assert "a.txt" in paths
            assert "sub/b.txt" in paths

    def test_skips_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(tmp, "real.txt"), "w").close()
            os.symlink("real.txt", os.path.join(tmp, "link.txt"))
            files = scan_directory(tmp)
            paths = {f["path"] for f in files}
            assert "link.txt" not in paths
            assert "real.txt" in paths

    def test_skips_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.mkdir(os.path.join(tmp, "subdir"))
            open(os.path.join(tmp, "f.txt"), "w").close()
            files = scan_directory(tmp)
            paths = {f["path"] for f in files}
            assert "subdir" not in paths

    def test_hidden_files_included(self):
        with tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(tmp, ".hidden"), "w").close()
            files = scan_directory(tmp)
            paths = {f["path"] for f in files}
            assert ".hidden" in paths

    def test_empty_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = scan_directory(tmp)
            assert files == []

    def test_has_mtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            fpath = os.path.join(tmp, "f.txt")
            open(fpath, "w").close()
            files = scan_directory(tmp)
            assert isinstance(files[0]["mtime"], float)


class TestBuildManifest:
    def test_serializes_to_json(self):
        files = [{"path": "a.txt", "mtime": 100.0}]
        data = build_manifest(files)
        parsed = json.loads(data)
        assert parsed == files


class TestComputeDiff:
    def test_new_on_client_requests_from_client(self):
        server = []
        client = [{"path": "a.txt", "mtime": 100.0}]
        result = compute_diff(server, client)
        assert len(result["request_from_client"]) == 1
        assert result["request_from_client"][0]["path"] == "a.txt"
        assert len(result["send_to_client"]) == 0

    def test_new_on_server_sends_to_client(self):
        server = [{"path": "a.txt", "mtime": 100.0}]
        client = []
        result = compute_diff(server, client)
        assert len(result["send_to_client"]) == 1
        assert result["send_to_client"][0]["path"] == "a.txt"
        assert len(result["request_from_client"]) == 0

    def test_same_second_mtime_skipped(self):
        server = [{"path": "a.txt", "mtime": 100.0}]
        client = [{"path": "a.txt", "mtime": 100.5}]
        result = compute_diff(server, client)
        assert len(result["send_to_client"]) == 0
        assert len(result["request_from_client"]) == 0

    def test_newer_on_server_wins(self):
        server = [{"path": "a.txt", "mtime": 200.0}]
        client = [{"path": "a.txt", "mtime": 100.0}]
        result = compute_diff(server, client)
        assert len(result["send_to_client"]) == 1
        assert len(result["request_from_client"]) == 0

    def test_newer_on_client_wins(self):
        server = [{"path": "a.txt", "mtime": 100.0}]
        client = [{"path": "a.txt", "mtime": 200.0}]
        result = compute_diff(server, client)
        assert len(result["request_from_client"]) == 1
        assert len(result["send_to_client"]) == 0


class TestFrameProtocol:
    def test_send_recv_frame(self):
        a, b = socket.socketpair()
        data = b"hello world"
        send_frame(a, data)
        result = recv_frame(b)
        assert result == data
        a.close()
        b.close()

    def test_recv_frame_returns_none_on_sentinel(self):
        a, b = socket.socketpair()
        a.sendall(struct.pack(">Q", 0))
        result = recv_frame(b)
        assert result is None
        a.close()
        b.close()


class TestFileTransfer:
    def test_send_recv_file_frame(self):
        a, b = socket.socketpair()
        with tempfile.TemporaryDirectory() as tmp:
            fpath = os.path.join(tmp, "test.txt")
            with open(fpath, "w") as f:
                f.write("file content")
            entry = {"path": "test.txt", "mtime": os.path.getmtime(fpath)}

            def sender():
                send_file_frame(a, tmp, entry)
                a.close()

            t = threading.Thread(target=sender)
            t.start()

            with tempfile.TemporaryDirectory() as dest:
                result = recv_file_frame(b, dest)
                assert result is not None
                assert result["path"] == "test.txt"
                dest_path = os.path.join(dest, "test.txt")
                assert os.path.exists(dest_path)
                with open(dest_path) as f:
                    assert f.read() == "file content"
            b.close()
            t.join()

    def test_send_file_not_found_skips_gracefully(self):
        a, b = socket.socketpair()
        with tempfile.TemporaryDirectory() as tmp:
            entry = {"path": "nonexistent.txt", "mtime": 0}

            def sender():
                send_file_frame(a, tmp, entry)
                send_end_phase(a)
                a.close()

            t = threading.Thread(target=sender)
            t.start()

            result = recv_file_frame(b, tmp)
            assert result == {"skipped": True}
            result = recv_file_frame(b, tmp)
            assert result is None
            b.close()
            t.join()
