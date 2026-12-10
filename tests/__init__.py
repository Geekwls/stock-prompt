"""
tests package initialization.

Guarantees full isolation from production user storage (~/.stock-prompt)
during test runs (unittest / pytest) if STOCK_PROMPT_HOME is not explicitly set.
"""

import atexit
import os
import shutil
import tempfile

if "STOCK_PROMPT_HOME" not in os.environ:
    _SESSION_DIR = tempfile.mkdtemp(prefix="sp-test-session-")
    os.environ["STOCK_PROMPT_HOME"] = _SESSION_DIR

    def _cleanup():
        shutil.rmtree(_SESSION_DIR, ignore_errors=True)

    atexit.register(_cleanup)
"""tests package.

测试必须在完全离线环境运行：任何真实外网访问都说明某个用例漏了 mock，
会让 CI 变成「看网络脸色」。此处统一拦截非本机连接。
"""

import socket as _socket

_ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
_ORIGINAL_CONNECT = _socket.socket.connect


def _guarded_connect(self, address, *args, **kwargs):
    host = address[0] if isinstance(address, tuple) and address else address
    if isinstance(host, str) and host not in _ALLOWED_HOSTS:
        raise RuntimeError(
            f"network_guard: 测试试图访问真实外网 {host}:{address[1] if isinstance(address, tuple) and len(address) > 1 else '?'}，"
            "请为该用例补 mock（fetch_* 或 MCP 子源）"
        )
    return _ORIGINAL_CONNECT(self, address, *args, **kwargs)


_socket.socket.connect = _guarded_connect

