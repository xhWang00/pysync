#!/usr/bin/env python3
import argparse
import json
import socket
import struct
import sys
from sync import scan_directory, build_manifest, send_frame, recv_frame, send_end_phase, send_file_frame, recv_file_frame


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="pysync client — LAN file synchronizer")
    parser.add_argument("--dir", required=True, help="Directory to synchronize")
    parser.add_argument("--host", required=True, help="Server IP address")
    parser.add_argument("--port", type=int, default=9876, help="TCP port (default: 9876)")
    parser.add_argument("--timeout", type=int, default=60, help="Connection timeout in seconds (default: 60)")
    return parser.parse_args(argv)


def main():
    args = parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(args.timeout)

    try:
        sock.connect((args.host, args.port))
    except (socket.timeout, ConnectionRefusedError, OSError) as e:
        print(f"client: connection failed — {e}", file=sys.stderr)
        sys.exit(1)

    with sock:
        files = scan_directory(args.dir)
        manifest = build_manifest(files)
        send_frame(sock, manifest)

        response_data = recv_frame(sock)
        if response_data is None:
            print("client: empty response from server", file=sys.stderr)
            sys.exit(1)

        try:
            diff = json.loads(response_data)
        except json.JSONDecodeError:
            print("client: invalid response JSON from server", file=sys.stderr)
            sys.exit(1)

        # Phase 1: send files requested by server
        for entry in diff.get("request_from_client", []):
            send_file_frame(sock, args.dir, entry)
        send_end_phase(sock)

        # Phase 2: receive files from server
        while True:
            result = recv_file_frame(sock, args.dir)
            if result is None:
                break
            if result.get("skipped"):
                continue


if __name__ == "__main__":
    main()
