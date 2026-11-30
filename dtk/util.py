"""共用的小工具：稳定编码、摘要、原子写入、只发布一次的固定文件。

来源：evidence_verify.py（encode/digest/atomic）、secretary_trial.py（data/sha/publish）。
"""
import hashlib
import json
import os
import tempfile
from pathlib import Path


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


sha = digest


def file_hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def encode(value):
    """规范化 JSON：键排序、紧凑分隔、末尾换行。同一值两次编码字节一致。"""
    return (json.dumps(value, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":"), allow_nan=False) + "\n").encode()


data = encode


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def atomic(path, raw):
    """先写临时文件再替换，失败不留下半个文件。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(raw)
        name = tmp.name
    try:
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def publish(path, raw):
    """只发布完整文件。同内容重放无害，不同内容拒绝覆盖（须另开版本）。

    同卷硬链接相当于原子的“仅在目标不存在时创建”。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(raw)
        tmp = Path(stream.name)
    try:
        try:
            os.link(tmp, path)
        except FileExistsError:
            if path.read_bytes() != raw:
                raise ValueError("固定文件已有不同内容 " + str(path)) from None
    finally:
        tmp.unlink()


def strict_object(pairs):
    """JSON 对象不允许重复键。"""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON 字段重复 " + str(key))
        result[key] = value
    return result


def records(path):
    """读 JSONL；文件不存在时返回空表。"""
    path = Path(path)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_bytes().decode("utf-8-sig").splitlines() if line.strip()]


def write_records(path, rows):
    atomic(path, b"".join(encode(r) for r in rows))


def read_json(path):
    return json.loads(Path(path).read_bytes().decode("utf-8-sig"))


def clipped(text, n):
    return text if len(text) <= n else text[:n] + "…〔截断〕"
