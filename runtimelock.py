"""运行实例锁。

启动脚本需要在不启动 Python 的情况下判断服务是否在运行。做法是由服务进程
对 ``.run/server-<端口>.lock`` 加一个字节的排他锁；批处理用一次追加写入就能
判断锁是否被占用（被占用即已在运行），耗时只有几毫秒。
"""

import os

try:
    import msvcrt
except ImportError:  # 非 Windows 平台不启用文件锁
    msvcrt = None

_handle = None


def acquire(path):
    global _handle
    if not path or msvcrt is None:
        return None

    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)

    handle = open(path, "a+b")
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        handle.write(b"\0")
        handle.flush()
    handle.seek(0)
    try:
        # 锁住足够大的范围，连追加写入也会失败，批处理据此判断“已在运行”
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 0x7FFFFFFF)
    except OSError:
        handle.close()
        raise RuntimeError("已有实例在运行（锁文件被占用）：%s" % path)

    _handle = handle
    return handle
