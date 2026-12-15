"""运行实例锁：同一时间只允许一个服务进程。"""

import pytest

pytest.importorskip("msvcrt")

from runtimelock import acquire  # noqa: E402


def test_lock_rejects_second_instance(tmp_path):
    path = tmp_path / "server.lock"
    handle = acquire(str(path))
    assert handle is not None
    try:
        with pytest.raises(RuntimeError):
            acquire(str(path))
    finally:
        handle.close()

    # 释放后可以重新获取
    again = acquire(str(path))
    again.close()
