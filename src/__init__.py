"""SteamPatchLibrary 核心模块。

版本号不写在这里：唯一来源是仓库根的 ``version.env``，见 :mod:`src.version`。
"""
from .version import read_version

__version__ = read_version()

__all__ = ["__version__", "read_version"]
