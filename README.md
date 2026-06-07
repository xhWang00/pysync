# pysync — LAN File Synchronizer

A pair of Python scripts that synchronize files between two computers on the same network. One-shot, two-way sync: run both scripts, files are exchanged, then they exit.

Zero external dependencies — stdlib only.

## Usage

```bash
# On the server (receiving end):
python server.py --dir /path/to/sync/dir [--port 9876] [--timeout 60]

# On the client (initiating end):
python client.py --dir /path/to/sync/dir --host 192.168.1.100 [--port 9876] [--timeout 60]
```

### Options

| Flag | Description | Default |
|------|-------------|---------|
| `--dir` | Directory to synchronize (required) | — |
| `--host` | Server IP address (client, required) | — |
| `--port` | TCP port | `9876` |
| `--timeout` | Connection/read timeout in seconds | `60` |

## How It Works

1. **Client connects** to the server over TCP.
2. **Client sends its file manifest** — a JSON array of `{path, mtime}` entries for every file in `--dir`.
3. **Server compares** the client's manifest against its own filesystem:
   - Files only on one side are copied to the other side.
   - Files on both sides: the newer mtime (1-second granularity) wins.
   - Identical mtimes → skip. No deletions.
4. **Two-phase file transfer:**
   - **Phase 1:** Client sends each requested file (alphabetical).
   - **Phase 2:** Server sends each requested file (alphabetical).
5. **Connection closes.**

Each transferred file is printed to stdout: `send <path>` or `recv <path>`. Warnings go to stderr.

## Protocol

Messages use length-prefixed framing:

```
[8 bytes: total_length as big-endian uint64]
[8 bytes: header_length as big-endian uint64]
[JSON header: {"path": "relative/path", "mtime": 1234567890.0}]
[raw file bytes: exactly (total_length - header_length) bytes]
```

- `total_length=0` signals the receiver to skip a file.
- A JSON header with `path=""` signals the end of a transfer phase.
- Paths containing `..` or attempting directory escape are rejected.

## Testing

```bash
pytest tests/test_sync.py test_pysync.py -v
```

Unit tests cover all sync logic. Integration tests run both scripts as subprocesses using random ports.
