# pysync: LAN File Synchronizer

## Overview

pysync is a pair of Python scripts (`server.py`, `client.py`) that synchronize files between two computers on the same WiFi network. It uses a one-shot, two-way sync model: run both scripts, files are exchanged, then they exit.

## CLI Interface

```
server.py --dir PATH [--port PORT]
client.py --dir PATH --host HOST [--port PORT]
```

- `--dir` (required): path to the folder to synchronize
- `--port` (optional): TCP port, defaults to 9876
- `--host` (client, required): IP address of the server

The server binds to `0.0.0.0`; the client connects to the given host.

## Protocol

1. Client opens a TCP connection to the server.
2. Client sends its file manifest as a JSON array. Each entry: `{"path": "relative/path", "mtime": 1234567890.0}`.
3. Server compares the received manifest against its own filesystem. For each file:
   - Only on client → server adds it to a "request from client" list
   - Only on server → server adds it to a "send to client" list
   - On both, different mtime → the newer one wins, added to the appropriate list
   - On both, same mtime → skip
   - No deletions ever: files existing on only one side are copied, never removed.
4. Server sends a JSON response with two lists: `send_to_client` (path + mtime) and `request_from_client` (path + mtime).
5. Client receives the response, then sends each requested file (step 3 list) and receives each server file (step 2 list). Transfers happen in two sequential phases: all files from client to server first, then all files from server to client.
6. Connection closes.

## File Transfer Framing

Each file is framed as:

```
[8 bytes: content length as big-endian uint64]
[JSON header: {"path": "relative/path", "mtime": 1234567890.0}]
[raw file bytes: exactly content_length bytes]
```

The receiver reads the length, parses the header, then reads exactly `content_length` bytes. It writes the file at the given relative path under its sync directory and sets the mtime to match.

## Error Handling

- Connection refused/timeout → print error, exit code 1
- Transfer interrupted mid-file → log warning, skip that file, continue
- File cannot be read (permissions, not found) → log warning, skip
- File cannot be written (permissions, disk full) → log warning, skip
- Invalid manifest JSON → log error, exit code 1
- Server handles one client at a time

## Implementation

Two files, zero external dependencies (stdlib only):

- `server.py`: binds to `0.0.0.0`, accepts one connection, runs sync, exits
- `client.py`: connects to server, runs sync, exits

Both share the same sync logic: scan directory → build manifest → exchange manifests → compute diff → transfer files.

## Testing

A test script (`test_pysync.py`) creates isolated temp directories simulating server and client folders, runs both scripts in subprocesses, and verifies the resulting directory contents. Scenarios:

- New files on each side propagate to both
- Conflict: newer mtime replaces older on both sides
- Identical files (same mtime) are skipped
- Error on missing source file is handled gracefully
