from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROUTE_DIR = Path(__file__).resolve().parent.parent / "src/flow/skills/route"
if str(ROUTE_DIR) not in sys.path:
    sys.path.insert(0, str(ROUTE_DIR))


def read_required_utf8(path: Path, err_cls: type[Exception], *, root: Path | None = None, label: str | None = None) -> str:
    tag = label or str(path.relative_to(root) if root is not None else path)
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise err_cls(f"缺少或无法读取{tag}：{path}（{exc.strerror or exc}）") from exc
    if root is not None:
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise err_cls(f"{tag}越出仓库根目录：{path}") from exc
    if not resolved.is_file():
        raise err_cls(f"{tag}不是普通文件：{path}")
    try:
        content = resolved.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise err_cls(f"{tag}无法按 UTF-8 读取：{path}（{exc}）") from exc
    if not content.strip():
        raise err_cls(f"{tag}为空：{path}")
    return content


def source_commit(root: Path) -> str:
    try:
        res = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True, timeout=5)
        return res.stdout.strip() or "unversioned"
    except (OSError, subprocess.SubprocessError):
        return "unversioned"


def digest_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_bytes(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def compute_content_digest(payload: dict[str, object]) -> str:
    return hashlib.sha256(canonical_bytes({k: v for k, v in payload.items() if k != "content_digest"})).hexdigest()


def no_duplicate_keys(pairs: list[tuple[str, object]], err_cls: type[Exception]) -> dict[str, object]:
    out: dict[str, object] = {}
    for k, v in pairs:
        if k in out:
            raise err_cls(f"JSON 里有重复字段：{k}")
        out[k] = v
    return out


def find_route_dir(root: Path, err_cls: type[Exception]) -> Path:
    try:
        root = root.resolve(strict=True)
    except OSError as exc:
        raise err_cls(f"仓库根目录不存在：{root}（{exc.strerror or exc}）") from exc
    if not root.is_dir():
        raise err_cls(f"仓库根目录不是目录：{root}")
    for candidate in (root / "src/flow/skills/route", root / "skills/route", root / "plugins/flow/skills/route", root):
        if (candidate / "stages.md").is_file() or (candidate / "tool-policy.json").is_file():
            return candidate
    raise err_cls(f"找不到 stages.md 和 tool-policy.json：{root}")
