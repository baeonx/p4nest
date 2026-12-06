from __future__ import annotations

import socket
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        print("usage: _inject INTERFACE PACKET_FILE", file=sys.stderr)
        return 2
    interface, packet_file = args
    data = Path(packet_file).read_bytes()
    if not data:
        print("empty packet", file=sys.stderr)
        return 1
    sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
    try:
        sock.bind((interface, 0))
        sock.send(data)
    finally:
        sock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
