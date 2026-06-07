#!/usr/bin/env python3
import argparse
import json
import socket
import struct
import sys
from sync import scan_directory, compute_diff, send_frame, recv_frame, send_end_phase, send_file_frame, recv_file_frame


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="pysync server — LAN file synchronizer")
    parser.add_argument("--dir", required=True, help="Directory to synchronize")
    parser.add_argument("--port", type=int, default=9876, help="TCP port (default: 9876)")
    parser.add_argument("--timeout", type=int, default=60, help="Connection timeout in seconds (default: 60)")
    return parser.parse_args(argv)


def main():
    args = parse_args()

    server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_sock.bind(("0.0.0.0", args.port))
    server_sock.listen(1)
    server_sock.settimeout(args.timeout)

    try:
        conn, addr = server_sock.accept()
    except socket.timeout:
        print("server: connection timeout", file=sys.stderr)
        sys.exit(1)

    conn.settimeout(args.timeout)

    with conn:
        manifest_data = recv_frame(conn)
        if manifest_data is None:
            print("server: empty manifest from client", file=sys.stderr)
            sys.exit(1)

        try:
            client_manifest = json.loads(manifest_data)
        except json.JSONDecodeError:
            print("server: invalid manifest JSON from client", file=sys.stderr)
            sys.exit(1)

        server_files = scan_directory(args.dir)
        diff = compute_diff(server_files, client_manifest)

        send_frame(conn, json.dumps(diff).encode())

        # Phase 1: receive requested files from client
        while True:
            result = recv_file_frame(conn, args.dir)
            if result is None:
                break
            if result.get("skipped"):
                continue

        # Phase 2: send files to client
        for entry in diff["send_to_client"]:
            send_file_frame(conn, args.dir, entry)
        send_end_phase(conn)

    server_sock.close()


if __name__ == "__main__":
    main()
