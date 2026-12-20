"""跨测试共享的 fixture。"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest


@pytest.fixture
def short_tmp():
    """macOS 的 AF_UNIX 路径上限约 104 字节，pytest 默认 tmp_path 太长。"""

    path = Path(tempfile.mkdtemp(prefix="pet-test-", dir="/tmp"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)
