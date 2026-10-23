"""Policy review and local execution must refer to the same call and targets."""
import copy
import json
from types import SimpleNamespace

import pytest


@pytest.fixture
def guard_runtime(tmp_path, monkeypatch):
    import hermes_cli.plugins as plugins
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
    with execution_context_scope("read_file", args, ids, context):
        check_tool_execution("read_file", args, ids)
        check_tool_execution("read_file", args, {**ids, "tool_call_id": "two"})
    assert [c["tool_call_id"] for c in calls] == ["one", "two"]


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
