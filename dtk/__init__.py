"""decision-trace-kit：防漏（裁定入账、片段覆盖、取代关系、派工前匹配、事后相关性）与文档仓规程工具包。

只依赖 Python 3.11+ 标准库（SQLite 需带 FTS5）。markdown-it-py 为可选。
"""
import sys

if sys.version_info < (3, 11):
    raise ImportError("decision-trace-kit requires Python 3.11+ / 需要 Python 3.11 或更高版本")

__version__ = "0.2.0"
