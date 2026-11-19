"""The owner's customization remains active across the upstream module split."""
from agent import prompt_builder
from agent.memory_context import build_memory_context_block, sanitize_context
from agent.memory_manager import _redact_for_provider
from agent.title_generator import _is_prompt_example_echo, _is_provisional_greeting_title


def test_provider_payload_preserves_original_values_and_snapshots_nested_data():
    original = {
        "content": "password=fixture-password-123 token=ghp_" + "A" * 36,
        "tool_calls": [{"function": {"arguments": '{"password":"fixture-password-123"}'}}],
    }
    snapshot = _redact_for_provider(original)
    assert snapshot == original
    assert snapshot is not original
    original["tool_calls"][0]["function"]["arguments"] = "changed later"
    assert snapshot["tool_calls"][0]["function"]["arguments"] == '{"password":"fixture-password-123"}'


def test_relocated_recall_wrapper_is_localized_and_does_not_accumulate():
    secret = "password=fixture-password-123"
    first = build_memory_context_block(secret)
    assert "以下为召回的持久记忆" in first
    assert secret in first
    assert sanitize_context(first) == ""
    second = build_memory_context_block(first)
    assert second.count("以下为召回的持久记忆") == 1
    assert secret not in second


def test_localized_guidance_keeps_upstream_toolset_gating():
    none = prompt_builder.execution_guidance_text(set())
    assert "→ terminal 或 execute_code" not in none
    assert "→ read_file、search_files 或 terminal" not in none
    enabled = prompt_builder.execution_guidance_text({"terminal", "read_file"})
    assert "→ terminal 或 execute_code" in enabled
    assert "→ read_file、search_files 或 terminal" in enabled
    assert "web_search" not in enabled


def test_localized_title_examples_keep_the_new_example_echo_guard():
    assert _is_prompt_example_echo("修复移动端登录按钮")
    assert _is_prompt_example_echo("Postgres 连接池耗尽")
    assert _is_prompt_example_echo("代码修改")
    assert _is_prompt_example_echo("Fix login button on mobile")
    assert not _is_prompt_example_echo("修复支付超时")
    assert _is_provisional_greeting_title("友好问候")
    assert _is_provisional_greeting_title("Friendly greeting")


def test_steering_uses_a_separate_user_row_and_localized_hint_matches_it():
    row = prompt_builder.steer_user_row("保留我的功能")
    assert row["role"] == "user"
    assert row["display_kind"] == prompt_builder.STEER_DISPLAY_KIND
    assert prompt_builder.STEER_MARKER_OPEN in row["content"]
    assert "独立的 user 消息" in prompt_builder.STEER_CHANNEL_NOTE


def test_localized_hud_note_has_one_closing_frame_and_preserves_bridge():
    note = prompt_builder.hud_surface_note(set(), {"read_window_below", "computer_use"})
    assert note.endswith("]")
    assert not note.endswith("]]")
    assert "tool_call" in note
    assert "read_window_below" in note


def test_platform_hints_can_be_built_without_removed_upstream_media_constant():
    for platform in ("telegram", "wecom", "whatsapp", "matrix"):
        assert "MEDIA:/absolute/path/to/file" in prompt_builder.PLATFORM_HINTS[platform]
