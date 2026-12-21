"""mda_manifest -- 证据清单（原始快照 / 版本 / 代码哈希 / 产物哈希）。

题面要求"原始快照、规则表、日志、代码和版本"，并且"他人可复算"。
manifest.json 就是这条证据链的总入口：

  inputs[]   每个输入文件：路径、字节数、sha256、mtime
  outputs[]  每个产物文件：相对路径、字节数、sha256
  code[]     每个脚本：文件名、字节数、sha256、行数
  versions   包版本 / 规则版本 / Python / 平台 / 关键库
  timing     各阶段耗时
  run        命令行参数、开始/结束时间
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import sys
import time
from typing import Any, Dict, Iterable, List, Optional

CODE_VERSION = "mda-skill/1.0.0"
RULES_VERSION = "cleaning-rules@1.0.0"
SCHEMA_VERSION = "mda-result/1.0"


def _sha256(path: str) -> Optional[str]:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        return h.hexdigest()
    except OSError:
        return None


def describe_file(path: str, root: str = "") -> dict:
    rec = {"path": path}
    if root:
        try:
            rec["rel"] = os.path.relpath(path, root).replace("\\", "/")
        except ValueError:
            rec["rel"] = path
    try:
        rec["bytes"] = os.path.getsize(path)
        rec["sha256"] = _sha256(path)
    except OSError as exc:
        rec["error"] = f"{type(exc).__name__}: {exc}"
    return rec


def snapshot_inputs(paths: Iterable[str], output_dir: str,
                    snapshot_dir_rel: str = "evidence/inputs") -> List[dict]:
    """把运行时输入文件的原始字节复制到 output/evidence/inputs/。

    题面要求"原始快照"。manifest 里的 sha256 只能证明"当时的路径指向过某个
    哈希"，不能证明"交出去的产物里保留了那份原始字节"；本函数把输入原样复制
    到产物内（不改编码、不重排、不裁剪），并记录来源、快照相对路径、字节数与
    双方 sha256。复制失败不静默：记录 error + unavailable=True（未产出/未核，
    由调用方按 soft 处理）；只有快照已复制但 matches_source=False 才是真实不一致。
    """
    paths = list(paths)
    snap_dir = os.path.join(output_dir, *snapshot_dir_rel.split("/"))
    records: List[dict] = []
    used = set()
    try:
        os.makedirs(snap_dir, exist_ok=True)
    except OSError as exc:
        return [{"source": p, "snapshot": None, "unavailable": True,
                 "error": f"{type(exc).__name__}: {exc}"}
                for p in paths]
    for p in paths:
        if not p:
            continue
        src = p
        if not os.path.isfile(src):
            records.append({"source": src, "snapshot": None, "unavailable": True,
                            "error": "source not found"})
            continue
        base = os.path.basename(src) or "input"
        name = base
        stem, ext = os.path.splitext(base)
        i = 1
        while name in used:
            name = f"{stem}_{i}{ext}"
            i += 1
        used.add(name)
        dest = os.path.join(snap_dir, name)
        rec: Dict[str, Any] = {
            "source": src,
            "snapshot": f"{snapshot_dir_rel}/{name}",
            "original_name": base,
        }
        same_file = False
        try:
            same_file = os.path.exists(dest) and os.path.samefile(src, dest)
            if not same_file:
                shutil.copyfile(src, dest)
            rec["bytes"] = os.path.getsize(dest)
            rec["sha256"] = _sha256(dest)
            rec["source_sha256"] = _sha256(src)
            rec["matches_source"] = bool(rec["sha256"]) and rec["sha256"] == rec["source_sha256"]
        except OSError as exc:
            if not same_file:
                try:
                    if os.path.exists(dest):
                        os.remove(dest)
                except OSError:
                    pass
            # 没有产出可用快照：归入“未产出/未核（soft）”，与“已复制但哈希不符”分开
            rec["snapshot"] = None
            rec["unavailable"] = True
            rec["error"] = f"{type(exc).__name__}: {exc}"
        records.append(rec)
    return records


def library_versions() -> dict:
    out = {"python": sys.version.split()[0]}
    for mod in ("numpy", "matplotlib", "pandas", "scipy"):
        try:
            m = __import__(mod)
            out[mod] = getattr(m, "__version__", "unknown")
        except Exception:
            out[mod] = None
    return out


def code_inventory(scripts_dir: str) -> List[dict]:
    out = []
    if not os.path.isdir(scripts_dir):
        return out
    for fn in sorted(os.listdir(scripts_dir)):
        if not fn.endswith(".py"):
            continue
        p = os.path.join(scripts_dir, fn)
        rec = describe_file(p)
        try:
            with open(p, "r", encoding="utf-8") as fh:
                rec["lines"] = sum(1 for _ in fh)
        except OSError:
            rec["lines"] = None
        out.append(rec)
    return out


def build_manifest(inputs: Iterable[str], output_dir: str, scripts_dir: str,
                   started_at: float, stage_times: Optional[Dict[str, float]] = None,
                   extra: Optional[dict] = None,
                   snapshots: Optional[Iterable[dict]] = None,
                   exclude: Iterable[str] = ("result.json",
                                             "evidence/manifest.json")) -> dict:
    """生成证据清单。

    exclude 里的产物不计算哈希（默认 result.json 与 manifest 自身）——这两者是
    自指的（manifest 描述产物、result.json 又回填 manifest 的摘要），互相哈希会
    形成无法自洽的环。排除项会记录在 self_referential_excluded 里，不做隐藏。
    """
    exclude_set = {e.replace("\\", "/") for e in exclude}
    snapshots_list = list(snapshots or [])
    snap_by_source: Dict[str, dict] = {}
    for s in snapshots_list:
        src = s.get("source")
        if src:
            snap_by_source[os.path.normcase(os.path.abspath(src))] = s
    input_records = []
    for p in inputs:
        rec = describe_file(p)
        snap = snap_by_source.get(os.path.normcase(os.path.abspath(p)))
        if snap:
            rec["snapshot"] = snap.get("snapshot")
            rec["snapshot_sha256"] = snap.get("sha256")
            if snap.get("error"):
                rec["snapshot_error"] = snap.get("error")
        input_records.append(rec)
    outputs: List[dict] = []
    excluded: List[str] = []
    for root, dirs, files in os.walk(output_dir):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git")]
        for fn in sorted(files):
            p = os.path.join(root, fn)
            rec = describe_file(p, output_dir)
            if rec.get("rel") in exclude_set:
                excluded.append(rec["rel"])
                continue
            outputs.append(rec)
    manifest = {
        "schema": SCHEMA_VERSION,
        "code_version": CODE_VERSION,
        "rules_version": RULES_VERSION,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "generated_at_local": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "libraries": library_versions(),
        "inputs": input_records,
        "input_snapshots": snapshots_list,
        "code": code_inventory(scripts_dir),
        "outputs": outputs,
        "n_outputs": len(outputs),
        "self_referential_excluded": sorted(excluded),
        "timing": {
            "total_seconds": round(time.time() - started_at, 3),
            "stages": {k: round(v, 3) for k, v in (stage_times or {}).items()},
        },
    }
    if extra:
        manifest.update(extra)
    return manifest
