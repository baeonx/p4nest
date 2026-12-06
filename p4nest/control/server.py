from __future__ import annotations

import fcntl
import hashlib
import logging
import os
import socket
import threading
from pathlib import Path
from typing import Any

from ..errors import ControlPlaneError
from .protocol import ControlProtocol, ControlResponse
from .service import ControlService

logger = logging.getLogger("p4nest.control.server")


def default_socket_path(log_dir: str | Path) -> Path:
    digest = hashlib.sha256(str(Path(log_dir).resolve()).encode("utf-8")).hexdigest()[:12]
    return Path("/tmp") / f"p4nest-{digest}.sock"


class ControlServer:
    def __init__(
        self,
        service: ControlService,
        *,
        socket_path: str | Path,
        lock_path: str | Path,
        timeout: float = 30.0,
    ) -> None:
        self.service = service
        self.socket_path = Path(socket_path)
        self.lock_path = Path(lock_path)
        self.timeout = float(timeout)
        if len(str(self.socket_path)) > 100:
            raise ControlPlaneError(
                f"control socket path is too long: {self.socket_path}"
            )
        self._listener: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock_handle: Any = None
        self._connections: set[threading.Thread] = set()

    def start(self) -> None:
        if self._listener is not None:
            return
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            handle = self.lock_path.open("a+", encoding="utf-8")
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            try:
                handle.close()
            except Exception:
                pass
            raise ControlPlaneError(
                f"another control server is running for {self.lock_path}"
            ) from exc
        self._lock_handle = handle
        try:
            self.socket_path.parent.mkdir(parents=True, exist_ok=True)
            self.socket_path.unlink(missing_ok=True)
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(str(self.socket_path))
            os.chmod(self.socket_path, 0o600)
            listener.listen(16)
            listener.settimeout(0.5)
            self._listener = listener
            self.service.start()
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._accept_loop, name="p4nest-control-server", daemon=True
            )
            self._thread.start()
        except Exception:
            self.service.stop()
            self._cleanup()
            raise

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            listener = self._listener
            if listener is None:
                return
            try:
                conn, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    return
                raise
            thread = threading.Thread(
                target=self._handle_connection,
                args=(conn,),
                name="p4nest-control-client",
                daemon=True,
            )
            self._connections.add(thread)
            thread.start()
            self._connections = {item for item in self._connections if item.is_alive()}

    def _handle_connection(self, conn: socket.socket) -> None:
        try:
            with conn:
                reader = conn.makefile("rb")
                writer = conn.makefile("wb")
                while not self._stop.is_set():
                    line = reader.readline()
                    if not line:
                        return
                    try:
                        request = ControlProtocol.decode_request(line)
                        response = self.service.submit(
                            request, timeout=self.timeout
                        )
                    except Exception as exc:
                        response = ControlResponse(
                            request_id="unknown", ok=False, error=str(exc)
                        )
                    writer.write(ControlProtocol.encode(response))
                    writer.flush()
        except OSError:
            return

    def stop(self) -> None:
        self._stop.set()
        listener = self._listener
        if listener is not None:
            try:
                listener.close()
            except OSError:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        for item in list(self._connections):
            if item.is_alive():
                item.join(timeout=1.0)
        self.service.stop()
        self._cleanup()

    def _cleanup(self) -> None:
        self._listener = None
        self._thread = None
        try:
            self.socket_path.unlink(missing_ok=True)
        except OSError:
            pass
        handle = self._lock_handle
        self._lock_handle = None
        if handle is not None:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                handle.close()
            except OSError:
                pass

    def __enter__(self) -> "ControlServer":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()
