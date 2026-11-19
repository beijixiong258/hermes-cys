"""Freeze a tool's local targets before policy review and dispatch.

Jev consumes this host-produced context. It is separate from model arguments;
unknown backends remain explicit instead of inheriting the host's cwd.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import stat as stat_types
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

_EXECUTION_SCOPE: ContextVar = ContextVar("hermes_authorized_tool_execution", default=None)
_FILE_TOOLS = frozenset({"read_file", "write_file", "patch", "search_files"})
_V4A_HEADER = re.compile(r"^(\*\*\*\s*(Update|Add|Delete)\s+File:\s*)(.+)$", re.MULTILINE)
_V4A_MOVE = re.compile(r"^(\*\*\*\s*Move\s+File:\s*)(.+?)\s*->\s*(.+)$", re.MULTILINE)


class ToolExecutionBlocked(PermissionError):
    """The final policy gate refused dispatch; observers must record blocked."""


def tool_args_digest(args: dict) -> str:
    encoded = json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _path_fingerprint(path: str) -> dict:
    try:
        stat = Path(path).lstat()
    except FileNotFoundError:
        return {"exists": False}
    except OSError as exc:
        return {"known": False, "error": type(exc).__name__}
    result = {"exists": True, "device": stat.st_dev, "inode": stat.st_ino, "mode": stat.st_mode}
    if stat_types.S_ISLNK(stat.st_mode):
        result["symlink"] = {"device": stat.st_dev, "inode": stat.st_ino, "mtime_ns": stat.st_mtime_ns,
                             "target": os.readlink(path)}
    if not stat_types.S_ISDIR(stat.st_mode):
        result.update(size=stat.st_size, mtime_ns=stat.st_mtime_ns, ctime_ns=stat.st_ctime_ns)
    return result


def prepare_tool_execution(tool_name: str, args: dict, *, task_id: str = "", session_id: str = "") -> tuple[dict, dict]:
    """Return copied canonical arguments and the matching, JSON-safe policy context.

    Only local path semantics are asserted in this first consumer. No environment
    is created, no file content is read, and no remote path is host-resolved.
    """
    from hermes_constants import hermes_home_key
    from tools.arg_coercion import coerce_tool_args
    from tools.file_tools_paths import (
        _resolve_base_dir, _resolve_entry_for_task, _resolve_path_for_task, _terminal_env_type_for_task,
    )

    canonical_args = coerce_tool_args(tool_name, copy.deepcopy(args))
    final_args = copy.deepcopy(canonical_args)
    context: dict[str, Any] = {
        "backend": "unknown", "effective_cwd": None, "path_semantics": "unresolved",
        "context_known": False, "resolved_paths": {}, "path_fingerprints": {},
        "profile_key": hermes_home_key(), "task_id": task_id or "", "session_id": session_id or "",
        "tool_name": tool_name,
    }
    try:
        backend = _terminal_env_type_for_task(task_id or "default")
        context["backend"] = backend
        if backend != "local":
            context["unresolved_reason"] = "backend_path_semantics_not_supported"
        else:
            base = str(_resolve_base_dir(task_id or "default"))
            if not os.path.isabs(base):
                raise ValueError("working directory is not absolute")
            context.update(effective_cwd=base, path_semantics="local", context_known=True)

            def resolve(value: str, key: str, *, entry: bool = False) -> str:
                from agent.file_safety import is_nt_namespace_path
                if is_nt_namespace_path(value):
                    raise ValueError("Windows NT namespace paths are not allowed")
                # Delete and Move act on the directory entry, not a symlink's referent.
                resolver = _resolve_entry_for_task if entry else _resolve_path_for_task
                target = str(resolver(value, task_id or "default"))
                context["resolved_paths"][key] = target
                context["path_fingerprints"][target] = _path_fingerprint(target)
                return target

            if tool_name in _FILE_TOOLS:
                path = final_args.get("path", "." if tool_name == "search_files" else None)
                if isinstance(path, str) and path:
                    final_args["path"] = resolve(path, "path")
                if tool_name == "patch" and final_args.get("mode") == "patch" and isinstance(final_args.get("patch"), str):
                    index = 0
                    def patch_path(value: str, *, entry: bool = False) -> str:
                        nonlocal index
                        index += 1
                        return resolve(value.strip(), f"patch[{index}]", entry=entry)
                    patch = _V4A_HEADER.sub(
                        lambda m: m.group(1) + patch_path(m.group(3), entry=m.group(2) == "Delete"), final_args["patch"])
                    final_args["patch"] = _V4A_MOVE.sub(
                        lambda m: m.group(1) + patch_path(m.group(2), entry=True) + " -> " + patch_path(m.group(3), entry=True),
                        patch)
            elif tool_name == "terminal":
                from tools.approval_context import get_current_session_key
                from tools.terminal_tool import get_session_cwd
                session_key = get_current_session_key(default="") or task_id or ""
                cwd = final_args.get("workdir") or get_session_cwd(session_key) or base
                final_args["workdir"] = resolve(cwd, "workdir")
                context["effective_cwd"] = final_args["workdir"]
    except (OSError, ValueError, RuntimeError, TypeError) as exc:
        # An unresolved context is a policy input, never an invented local target.
        final_args = copy.deepcopy(canonical_args)
        context.update(context_known=False, path_semantics="unresolved", effective_cwd=None,
                       resolved_paths={}, path_fingerprints={}, unresolved_reason=type(exc).__name__)
    context["args_digest"] = tool_args_digest(final_args)
    return final_args, context


def _identity(ids: dict) -> tuple:
    return tuple(ids.get(key) or "" for key in ("task_id", "session_id", "turn_id", "tool_call_id", "api_request_id"))


def active_execution_context(tool_name: str, args: dict, ids: dict) -> dict | None:
    """Reuse only this exact host-dispatched call; nested calls get their own gate."""
    active = _EXECUTION_SCOPE.get()
    if active is None:
        return None
    from hermes_constants import hermes_home_key
    name, digest, identity, context, _handoff = active
    if (name == tool_name and digest == tool_args_digest(args) and identity == _identity(ids)
            and context.get("profile_key") == hermes_home_key()):
        return copy.deepcopy(context)
    return None


@contextmanager
def execution_context_scope(tool_name: str, args: dict, ids: dict, context: dict, *, allow_reuse: bool = False):
    # Only host dispatch wrappers may hand off a check to the next real-handler
    # seam. Handler scopes are observation-only: nested tools get their own gate.
    token = _EXECUTION_SCOPE.set((tool_name, tool_args_digest(args), _identity(ids), copy.deepcopy(context),
                                  {"available": allow_reuse}))
    try:
        yield
    finally:
        _EXECUTION_SCOPE.reset(token)


def check_tool_execution(tool_name: str, args: dict, ids: dict, *, reuse_active: bool = False) -> tuple[dict, dict, str | None]:
    """Refresh targets after approval, then consult the final execution policy hook."""
    final_args, context = copy.deepcopy(args), {}
    try:
        active = active_execution_context(tool_name, args, ids) if reuse_active else None
        scope = _EXECUTION_SCOPE.get()
        if active is not None and scope[4]["available"]:
            scope[4]["available"] = False  # one host forwarding seam, not a reusable grant
            return final_args, active, None
        final_args, context = prepare_tool_execution(
            tool_name, args, task_id=ids.get("task_id", ""), session_id=ids.get("session_id", ""))
        from hermes_cli.plugins import resolve_pre_tool_execution_block
        block = resolve_pre_tool_execution_block(
            tool_name, copy.deepcopy(final_args), **ids, execution_context=copy.deepcopy(context))
    except (Exception, SystemExit) as exc:
        block = f"BLOCKED: execution policy failed ({type(exc).__name__})"
    if block is not None and not block.startswith("BLOCKED"):
        block = f"BLOCKED: {block}"
    return final_args, context, block
