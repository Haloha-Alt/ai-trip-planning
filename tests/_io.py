# @author: 甲
# @since: 2026-12-06
"""测试专用：可写的临时路径。

为什么不直接用 tempfile.mkdtemp()：本机沙箱只放行**临时根目录下的直接文件**，
新建子目录再往里写会被拒绝。测试不应该依赖项目目录（outputs/、.cache/）可写，
否则换一台只读工作区的机器就整片红。
"""

from __future__ import annotations

import tempfile
import uuid
from pathlib import Path

TMP = Path(tempfile.gettempdir())
RUN = uuid.uuid4().hex[:8]


def tmp_path(name: str) -> Path:
    """临时根目录下的唯一文件（不建子目录）。"""
    return TMP / ("dsh_test_%s_%s" % (RUN, name))
