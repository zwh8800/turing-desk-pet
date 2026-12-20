#!/usr/bin/env python3
"""合并/卸载本项目在 ~/.codex/hooks.json 中的用户级 hook 条目。"""

from __future__ import annotations

import argparse
import copy
import json
import os
import shlex
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
HOOK_PATH = REPO_ROOT / "codex-hooks" / "hook.py"
PYTHON_PATH = REPO_ROOT / ".venv" / "bin" / "python"
DEFAULT_HOOKS_FILE = Path.home() / ".codex" / "hooks.json"
HOOK_EVENTS = (
    "UserPromptSubmit",
    "PermissionRequest",
    "PostToolUse",
    "Stop",
    "Interrupt",
    "SessionEnd",
)
SYNC_HOOK_EVENTS = frozenset({"SessionEnd"})


def hook_command() -> str:
    return f"{shlex.quote(str(PYTHON_PATH))} {shlex.quote(str(HOOK_PATH))}"


def _is_ours(hook: Any) -> bool:
    if not isinstance(hook, dict):
        return False
    command = hook.get("command")
    return isinstance(command, str) and str(HOOK_PATH) in command


def _our_group(event: str, command: str) -> dict[str, Any]:
    hook: dict[str, Any] = {"type": "command", "command": command}
    if event not in SYNC_HOOK_EVENTS:
        hook["async"] = True
    return {"hooks": [hook]}


def install_into(document: dict[str, Any], command: str) -> dict[str, Any]:
    """返回合并后的新文档；格式意外的部分直接报错，不擅自覆盖。"""

    result = copy.deepcopy(document)
    hooks = result.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("hooks 不是对象")

    for event in HOOK_EVENTS:
        groups = hooks.get(event, [])
        if groups is None:
            groups = []
        if not isinstance(groups, list):
            raise ValueError(f"hooks.{event} 不是数组")
        kept_groups: list[Any] = []
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                raise ValueError(f"hooks.{event} 的条目格式不符合预期")
            kept_hooks = [hook for hook in group["hooks"] if not _is_ours(hook)]
            if len(kept_hooks) == len(group["hooks"]):
                kept_groups.append(copy.deepcopy(group))
            elif kept_hooks:
                new_group = copy.deepcopy(group)
                new_group["hooks"] = kept_hooks
                kept_groups.append(new_group)
        kept_groups.append(_our_group(event, command))
        hooks[event] = kept_groups
    return result


def uninstall_from(document: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(document)
    hooks = result.get("hooks")
    if not isinstance(hooks, dict):
        if hooks is None:
            result.pop("hooks", None)
            return result
        raise ValueError("hooks 不是对象")

    for event in HOOK_EVENTS:
        groups = hooks.get(event)
        if groups is None:
            continue
        if not isinstance(groups, list):
            raise ValueError(f"hooks.{event} 不是数组")
        remaining_groups: list[Any] = []
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                remaining_groups.append(group)
                continue
            kept_hooks = [hook for hook in group["hooks"] if not _is_ours(hook)]
            if len(kept_hooks) == len(group["hooks"]):
                remaining_groups.append(group)
            elif kept_hooks:
                new_group = copy.deepcopy(group)
                new_group["hooks"] = kept_hooks
                remaining_groups.append(new_group)
        if remaining_groups:
            hooks[event] = remaining_groups
        else:
            hooks.pop(event, None)

    if not hooks:
        result.pop("hooks", None)
    return result


def load_document(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取 {path}: {exc}") from exc
    if not isinstance(document, dict):
        raise ValueError(f"{path} 顶层不是 JSON 对象，未做修改")
    return document


def write_document(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        mode = stat.S_IMODE(path.stat().st_mode)
    else:
        mode = 0o600
    text = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="安装或卸载本项目在 Codex hooks.json 中的条目")
    parser.add_argument("action", choices=("install", "uninstall"))
    parser.add_argument("--hooks-file", type=Path, default=DEFAULT_HOOKS_FILE)
    args = parser.parse_args(argv)

    try:
        document = load_document(args.hooks_file)
        if args.action == "install":
            updated = install_into(document, hook_command())
            write_document(args.hooks_file, updated)
            print(f"已写入 {args.hooks_file}（SessionEnd 同步，其余事件 async=true）。")
            print("请到 Codex 的 设置 → Hooks 或 CLI /hooks 审核并信任；未信任时不会执行。")
        else:
            updated = uninstall_from(document)
            if updated:
                write_document(args.hooks_file, updated)
            elif args.hooks_file.exists():
                args.hooks_file.unlink()
            print(f"已移除 {args.hooks_file} 中本项目的 hook 条目。")
    except (OSError, ValueError) as exc:
        print(f"未做修改：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
