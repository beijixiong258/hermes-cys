"""Policy review and local execution must refer to the same call and targets."""
import copy
import json
from types import SimpleNamespace

import pytest


@pytest.fixture
def guard_runtime(tmp_path, monkeypatch):
    from hermes_cli import plugins
    import tools.terminal_tool as terminal
    import tools.file_tools as files
    from hermes_cli.plugins import PluginManager

    workspace = tmp_path / "workspace"
    decoy = tmp_path / "decoy"
    workspace.mkdir()
    decoy.mkdir()
    monkeypatch.chdir(decoy)
    monkeypatch.setenv("TERMINAL_ENV", "local")
    monkeypatch.setenv("TERMINAL_CWD", str(workspace))
    monkeypatch.setattr(terminal, "_session_cwd", {})
    monkeypatch.setattr(terminal, "_active_environments", {})
    monkeypatch.setattr(files, "_file_ops_cache", {})
    manager = PluginManager()
    manager._discovered = True
    monkeypatch.setattr(plugins, "get_plugin_manager", lambda: manager)
    return workspace, decoy, manager


def test_registry_read_keeps_reviewed_session_target_when_backend_cwd_differs(guard_runtime):
    from model_tools import handle_function_call
    from tools import terminal_tool
    from tools.file_tools import _get_file_ops

    workspace, decoy, manager = guard_runtime
    (workspace / "record.txt").write_text("EXPECTED_RESEARCH_RECORD", encoding="utf-8")
    (decoy / "record.txt").write_text("OTHER_SESSION_RECORD", encoding="utf-8")
    terminal_tool.record_session_cwd("task-a", str(workspace))
    terminal_tool.record_session_cwd("task-b", str(decoy))
    # A shared shell's cwd differs from the task-specific path anchor.
    _get_file_ops("task-a").env.cwd = str(decoy)
    events = []
    for hook in ("pre_tool_call", "pre_tool_execution", "post_tool_call"):
        manager._hooks[hook] = [lambda _hook=hook, **kw: events.append((_hook, copy.deepcopy(kw)))]
    original = {"path": "record.txt"}
    result = handle_function_call("read_file", original, task_id="task-a", session_id="session-a",
                                  turn_id="turn-a", tool_call_id="call-a")
    assert "EXPECTED_RESEARCH_RECORD" in result and "OTHER_SESSION_RECORD" not in result
    assert original == {"path": "record.txt"}
    assert [name for name, _ in events] == ["pre_tool_call", "pre_tool_execution", "post_tool_call"]
    for _, event in events:
        assert event["args"]["path"] == str(workspace / "record.txt")
        assert event["execution_context"]["resolved_paths"]["path"] == event["args"]["path"]
        assert event["session_id"] == "session-a"
        assert event["tool_call_id"] == "call-a"
    result_b = handle_function_call("read_file", original, task_id="task-b", session_id="session-b",
                                    turn_id="turn-b", tool_call_id="call-b")
    assert "OTHER_SESSION_RECORD" in result_b and "EXPECTED_RESEARCH_RECORD" not in result_b


def test_modifier_final_args_and_changed_file_are_rechecked_before_dispatch(guard_runtime):
    from model_tools import handle_function_call
    workspace, _, manager = guard_runtime
    protected = workspace / "source.txt"
    protected.write_text("PRESERVE", encoding="utf-8")
    reviewed = []
    posts = []

    def modifier(args, **kwargs):
        if args.get("path") != str(protected):
            return {"action": "modify", "args": {"path": "source.txt"}}

    def policy(args, execution_context, **kwargs):
        reviewed.append(copy.deepcopy(execution_context))
        if args.get("path") == str(protected):
            return {"action": "block", "message": "protected source"}

    manager._hooks["pre_tool_call"] = [modifier, policy]
    manager._hooks["post_tool_call"] = [lambda **kw: posts.append(kw)]
    result = handle_function_call("write_file", {"path": "report.txt", "content": "REPLACE"},
                                  task_id="task-a", session_id="session-a", turn_id="turn-a", tool_call_id="write")
    assert "protected source" in result
    assert protected.read_text() == "PRESERVE" and not (workspace / "report.txt").exists()
    assert len(reviewed) == 2
    assert posts[-1]["status"] == "blocked"

    approved = {}
    def remember(execution_context, **kwargs):
        approved.update(copy.deepcopy(execution_context))
    def final_policy(execution_context, **kwargs):
        if execution_context["path_fingerprints"] != approved["path_fingerprints"]:
            return {"action": "block", "message": "target changed after review"}
    def change_during_wait(next_call, args, **kwargs):
        protected.write_text("CHANGED_AFTER_REVIEW", encoding="utf-8")
        return next_call(args)
    manager._hooks["pre_tool_call"] = [remember]
    manager._hooks["pre_tool_execution"] = [final_policy]
    manager._middleware["tool_execution"] = [change_during_wait]
    result = handle_function_call("write_file", {"path": "source.txt", "content": "MUST_NOT_WRITE"},
                                  task_id="task-a", session_id="session-a", turn_id="turn-a", tool_call_id="changed")
    assert "target changed after review" in result
    assert protected.read_text() == "CHANGED_AFTER_REVIEW"
    assert posts[-1]["status"] == "blocked"


def test_execution_scope_does_not_authorize_different_nested_call(guard_runtime):
    from tools.tool_execution_context import check_tool_execution, execution_context_scope
    _, _, manager = guard_runtime
    calls = []
    manager._hooks["pre_tool_execution"] = [lambda **kw: calls.append(kw)]
    ids = dict(task_id="t", session_id="s", turn_id="r", tool_call_id="one", api_request_id="a")
    args, context, block = check_tool_execution("read_file", {"path": "record.txt"}, ids)
    assert block is None
    with execution_context_scope("read_file", args, ids, context, allow_reuse=True):
        check_tool_execution("read_file", args, ids, reuse_active=True)
        check_tool_execution("read_file", args, {**ids, "tool_call_id": "two"})
    assert [c["tool_call_id"] for c in calls] == ["one", "two"]


def test_same_nested_call_cannot_inherit_handler_authorization(guard_runtime):
    from tools.tool_execution_context import check_tool_execution, execution_context_scope
    _, _, manager = guard_runtime
    calls = []
    manager._hooks["pre_tool_execution"] = [lambda **kw: calls.append(kw)]
    ids = dict(task_id="t", session_id="s", turn_id="r", tool_call_id="same", api_request_id="a")
    args, context, _ = check_tool_execution("read_file", {"path": "record.txt"}, ids)
    with execution_context_scope("read_file", args, ids, context, allow_reuse=True):
        check_tool_execution("read_file", args, ids, reuse_active=True)
        # An explicit handoff is single-use, even for an identical nested call.
        check_tool_execution("read_file", args, ids, reuse_active=True)
    with execution_context_scope("read_file", args, ids, context):
        check_tool_execution("read_file", args, ids, reuse_active=True)
        check_tool_execution("read_file", args, ids)
    assert len(calls) == 4


def test_execution_scope_cannot_cross_profiles(guard_runtime, monkeypatch):
    import hermes_constants
    from tools.tool_execution_context import check_tool_execution, execution_context_scope
    _, _, manager = guard_runtime
    profile = ["profile-a"]
    monkeypatch.setattr(hermes_constants, "hermes_home_key", lambda: profile[0])
    events = []
    manager._hooks["pre_tool_execution"] = [lambda **kw: events.append(kw)]
    ids = dict(task_id="t", session_id="s", tool_call_id="c")
    args, context, _ = check_tool_execution("read_file", {"path": "record.txt"}, ids)
    with execution_context_scope("read_file", args, ids, context, allow_reuse=True):
        profile[0] = "profile-b"
        _, other, _ = check_tool_execution("read_file", args, ids, reuse_active=True)
    assert other["profile_key"] == "profile-b"
    assert [event["execution_context"]["profile_key"] for event in events] == ["profile-a", "profile-b"]


def test_v4a_delete_and_move_preserve_symlink_entry(guard_runtime):
    from tools.tool_execution_context import prepare_tool_execution
    workspace, _, _ = guard_runtime
    target = workspace / "data.txt"
    target.write_text("keep", encoding="utf-8")
    link = workspace / "pointer.txt"
    link.symlink_to(target)
    original = {"mode": "patch", "patch": (
        "*** Begin Patch\n***Delete File: pointer.txt\n"
        "***Move File: pointer.txt -> renamed.txt\n*** End Patch")}
    args, context = prepare_tool_execution("patch", original, task_id="t")
    assert f"***Delete File: {link}" in args["patch"]
    assert f"***Move File: {link} -> {workspace / 'renamed.txt'}" in args["patch"]
    assert str(target) not in args["patch"]
    assert context["path_fingerprints"][str(link)]["symlink"]["target"] == str(target)
    assert original["patch"].startswith("*** Begin Patch\n***Delete File: pointer.txt")


def test_nt_namespace_path_is_not_resolved_before_guard(guard_runtime, monkeypatch):
    from tools import file_tools_paths
    from tools.tool_execution_context import prepare_tool_execution
    monkeypatch.setattr(file_tools_paths, "_resolve_path_for_task",
                        lambda *a, **kw: pytest.fail("unsafe path must not trigger path resolution"))
    original = {"path": r"\\?\UNC\untrusted\share\secrets.txt"}
    args, context = prepare_tool_execution("read_file", original)
    assert args == original
    assert context["context_known"] is False and context["resolved_paths"] == {}


def test_unknown_backend_is_not_resolved_using_host_paths(guard_runtime, monkeypatch):
    from tools import file_tools_paths
    from tools.tool_execution_context import prepare_tool_execution
    monkeypatch.setattr(file_tools_paths, "_terminal_env_type_for_task", lambda task_id: "ssh")
    original = {"path": "~/private/report.txt"}
    args, context = prepare_tool_execution("read_file", original, task_id="remote")
    assert args == original
    assert context["backend"] == "ssh" and context["context_known"] is False
    assert context["effective_cwd"] is None and context["resolved_paths"] == {}


def test_turn_origin_keeps_synthetic_and_scheduled_input_out_of_human_authority():
    from agent.turn_context import _turn_input_origin
    human = SimpleNamespace(platform="cli")
    child = SimpleNamespace(platform="cli", _parent_session_id="parent", _host_input_origin="human")
    scheduled = SimpleNamespace(platform="cron", _host_input_origin="human")
    assert _turn_input_origin(human, {"role": "user", "content": "hello"}, None) == "human"
    assert _turn_input_origin(human, {"role": "user", "display_kind": "hidden"}, None) == "synthetic"
    assert _turn_input_origin(child, {"role": "user"}, None) == "subagent"
    assert _turn_input_origin(scheduled, {"role": "user"}, None) == "scheduled"
    assert _turn_input_origin(SimpleNamespace(platform=None), {"role": "user"}, None) == "unknown"
    assert _turn_input_origin(SimpleNamespace(platform=None), {"role": "user"}, {"role": "user"}) == "unknown"


def test_turn_origin_uses_gateway_admission_not_cli_platform(monkeypatch):
    import sys
    from contextvars import ContextVar
    from agent.turn_context import _turn_input_origin
    executing = ContextVar("test_executing_admission", default=True)
    viewer: ContextVar[object | None] = ContextVar("test_viewer_turn", default=None)
    monkeypatch.setitem(sys.modules, "gateway.session_ingress",
                        SimpleNamespace(executing_admission=executing, viewer_turn=viewer))
    agent = SimpleNamespace(platform="cli", _host_input_origin="human")
    assert _turn_input_origin(agent, {"role": "user"}, None) == "synthetic"
    token = viewer.set(object())
    try:
        assert _turn_input_origin(agent, {"role": "user"}, None) == "human"
        assert _turn_input_origin(agent, {"role": "user", "display_kind": "hidden"}, None) == "synthetic"
    finally:
        viewer.reset(token)


def test_inline_invoke_keeps_final_gate_normalization_and_result_transform(guard_runtime):
    from agent.agent_runtime_helpers import invoke_tool
    from tools.todo_tool import TodoStore
    _, _, manager = guard_runtime
    store = TodoStore()
    store.write([{"id": "existing", "content": "keep", "status": "pending"}])
    agent = SimpleNamespace(session_id="inline-session", _current_turn_id="inline-turn", _todo_store=store)
    events = []
    for hook in ("pre_tool_call", "pre_tool_execution", "post_tool_call"):
        manager._hooks[hook] = [lambda _hook=hook, **kw: events.append((_hook, copy.deepcopy(kw)))]
    manager._hooks["transform_tool_result"] = [lambda **kw: "INLINE_TRANSFORMED"]
    original = {"todos": '[{"id":"new","content":"add","status":"pending"}]', "merge": "true"}
    result = invoke_tool(agent, "todo_list", original, "inline-task", tool_call_id="inline-call")
    assert result == "INLINE_TRANSFORMED"
    assert [item["id"] for item in store.read()] == ["existing", "new"]
    assert original["merge"] == "true" and isinstance(original["todos"], str)
    assert [name for name, _ in events] == ["pre_tool_call", "pre_tool_execution", "post_tool_call"]
    for _, event in events:
        assert event["args"]["merge"] is True and isinstance(event["args"]["todos"], list)
        assert event["execution_context"]["args_digest"] == events[0][1]["execution_context"]["args_digest"]
    assert events[-1][1]["status"] == "ok" and events[-1][1]["duration_ms"] >= 0


def test_inline_execution_refusal_is_blocked_without_running_handler(guard_runtime):
    from agent.agent_runtime_helpers import invoke_tool
    from tools.todo_tool import TodoStore
    _, _, manager = guard_runtime
    store = TodoStore()
    agent = SimpleNamespace(session_id="inline-session", _current_turn_id="inline-turn", _todo_store=store)
    manager._hooks["pre_tool_execution"] = [lambda **kw: {"action": "block", "message": "inline refused"}]
    posts = []
    manager._hooks["post_tool_call"] = [lambda **kw: posts.append(kw)]
    result = invoke_tool(agent, "todo_list", {"todos": [{"id": "no", "content": "no", "status": "pending"}]},
                         "inline-task", tool_call_id="inline-call")
    assert "inline refused" in result and store.read() == []
    assert len(posts) == 1 and posts[0]["status"] == "blocked"


@pytest.mark.parametrize("blocked", [False, True])
def test_connector_dispatch_passes_the_final_execution_gate(guard_runtime, monkeypatch, blocked):
    import model_tools
    from tools import connectors
    _, _, manager = guard_runtime
    monkeypatch.setattr(model_tools, "_select_tool_names", lambda *a, **kw: {"manage_connections"})
    dispatched = []
    monkeypatch.setattr(connectors, "dispatch_connector_call", lambda *a: dispatched.append(a) or "CONNECTED")
    final = []
    def policy(tool_name, args, execution_context):
        final.append((tool_name, args, execution_context))
        return {"action": "block", "message": "connector refused"} if blocked else None
    manager._hooks["pre_tool_execution"] = [policy]
    posts = []
    manager._hooks["post_tool_call"] = [lambda **kw: posts.append(kw)]
    result = model_tools.handle_function_call("connectors__mail__send", {"text": "hello"}, task_id="connector-task",
                                              session_id="connector-session", tool_call_id="connector-call")
    assert len(final) == 1 and final[0][0] == "connectors__mail__send"
    assert len(posts) == 1
    if blocked:
        assert "connector refused" in result and dispatched == []
        assert posts[0]["status"] == "blocked"
    else:
        assert result == "CONNECTED" and len(dispatched) == 1
        assert posts[0]["status"] == "ok"


@pytest.mark.parametrize("async_hooks", [False, True])
def test_policy_hooks_isolate_mutations_and_keep_narrow_callbacks_compatible(guard_runtime, monkeypatch, async_hooks):
    import asyncio
    from hermes_cli import plugins
    _, _, manager = guard_runtime
    monkeypatch.setattr(plugins, "_resolve_hook_callback_timeout", lambda: 0)
    seen = []
    def mutate(args):
        args["path"] = "mutated"
    def observe(args, execution_context):
        seen.append((args["path"], execution_context["effective_cwd"]))
    manager._hooks["pre_tool_execution"] = [mutate, observe]
    payload = {"args": {"path": "reviewed"}, "execution_context": {"effective_cwd": "frozen"}}
    if async_hooks:
        asyncio.run(manager.ainvoke_hook("pre_tool_execution", **payload))
    else:
        manager.invoke_hook("pre_tool_execution", **payload)
    assert seen == [("reviewed", "frozen")] and payload["args"]["path"] == "reviewed"


@pytest.mark.parametrize("error_type", [RuntimeError, SystemExit])
def test_execution_policy_failure_is_fail_closed_and_observed_as_blocked(guard_runtime, error_type):
    from model_tools import handle_function_call
    workspace, _, manager = guard_runtime
    target = workspace / "keep.txt"
    target.write_text("ORIGINAL", encoding="utf-8")
    def crash(**kwargs):
        raise error_type("policy failure")
    manager._hooks["pre_tool_execution"] = [crash]
    posts = []
    manager._hooks["post_tool_call"] = [lambda **kw: posts.append(kw)]
    result = handle_function_call("write_file", {"path": "keep.txt", "content": "REPLACE"},
                                  task_id="t", session_id="s", tool_call_id="c")
    assert "BLOCKED" in result and target.read_text() == "ORIGINAL"
    assert len(posts) == 1 and posts[0]["status"] == "blocked"


def test_timed_out_execution_policy_cannot_fall_through_to_handler(guard_runtime, monkeypatch):
    from hermes_cli import plugins
    from hermes_cli.plugins_dispatch import _HOOK_SKIPPED
    from tools.tool_execution_context import check_tool_execution
    _, _, manager = guard_runtime
    monkeypatch.setattr(plugins, "_resolve_hook_callback_timeout", lambda: 1)
    monkeypatch.setattr(manager, "_run_hook_callback_bounded", lambda *a: _HOOK_SKIPPED)
    manager._hooks["pre_tool_execution"] = [lambda **kw: None]
    _, _, blocked = check_tool_execution("read_file", {"path": "record.txt"},
                                         {"session_id": "s", "tool_call_id": "c"})
    assert blocked is not None and "pre_tool_execution" in blocked and "timed out" in blocked


@pytest.mark.parametrize("concurrent", [False, True])
def test_agent_execution_paths_keep_pre_final_and_post_context_identical(guard_runtime, concurrent):
    from unittest.mock import patch
    from run_agent import AIAgent
    workspace, _, manager = guard_runtime
    target = workspace / "reading.txt"
    target.write_text("MEASURED_TEMPERATURE_18", encoding="utf-8")
    schema = {"type": "function", "function": {"name": "read_file", "description": "read",
              "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}}
    with patch("model_tools.get_tool_definitions", return_value=[schema]), \
         patch("model_tools.check_toolset_requirements", return_value={}), \
         patch("hermes_cli.config.load_config", return_value={}), \
         patch("hermes_cli.config.load_config_readonly", return_value={}), \
         patch("agent.process_bootstrap.OpenAI"):
        agent = AIAgent(api_key="test-key-for-local-regression", base_url="http://127.0.0.1:1/v1",
                        quiet_mode=True, skip_context_files=True, skip_memory=True, platform="cli")
    agent._current_turn_id = "turn-local"
    agent._current_api_request_id = "api-local"
    agent.compression_enabled = False
    agent.save_trajectories = False
    observed = []
    for hook in ("pre_tool_call", "pre_tool_execution", "post_tool_call"):
        manager._hooks[hook] = [lambda _hook=hook, **kw: observed.append((_hook, copy.deepcopy(kw)))]
    call = SimpleNamespace(id="call-local", type="function", function=SimpleNamespace(
        name="read_file", arguments=json.dumps({"path": "reading.txt"})))
    message = SimpleNamespace(content="", tool_calls=[call])
    messages = []
    execute = agent._execute_tool_calls_concurrent if concurrent else agent._execute_tool_calls_sequential
    execute(message, messages, "task-local")
    assert len(messages) == 1 and "MEASURED_TEMPERATURE_18" in str(messages[0]["content"])
    assert [name for name, _ in observed] == ["pre_tool_call", "pre_tool_execution", "post_tool_call"]
    first = observed[0][1]
    for _, event in observed:
        assert event["execution_context"] == first["execution_context"]
        assert event["args"]["path"] == str(target)
        assert event["session_id"] == agent.session_id
        assert event["turn_id"] == "turn-local"
        assert event["tool_call_id"] == "call-local"
