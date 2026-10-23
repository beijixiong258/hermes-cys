"""Prompt-only paragraph formatting; memory storage stays compatible."""

import pytest

from tools.memory_tool_store import ENTRY_DELIMITER, MEMORY_BLOCK_HEADERS, MemoryStore


@pytest.mark.parametrize("target", ["memory", "user"])
def test_prompt_entries_use_plain_paragraphs(target):
    store = MemoryStore()
    entries = ["第一条。\n补充说明。", "第二条。"]
    usage = store._usage_pct(target, len(ENTRY_DELIMITER.join(entries)))
    expected = f"{MEMORY_BLOCK_HEADERS[target]} [{usage}]\n\n" + "\n\n".join(entries)

    assert store._render_block(target, entries) == expected


@pytest.mark.parametrize("target", ["memory", "user"])
def test_empty_prompt_block_remains_empty(target):
    assert MemoryStore()._render_block(target, []) == ""


@pytest.mark.parametrize("target", ["memory", "user"])
def test_paragraph_display_preserves_storage_and_frozen_snapshot(target, tmp_path, monkeypatch):
    monkeypatch.setattr("tools.memory_tool.get_memory_dir", lambda: tmp_path)
    entries = ["第一条。\n\n条目内的自然分段。", "第二条。"]
    path = tmp_path / ("USER.md" if target == "user" else "MEMORY.md")
    stored_text = ENTRY_DELIMITER.join(entries)
    path.write_text(stored_text, encoding="utf-8")
    store = MemoryStore()
    store.load_from_disk()

    assert store._entries_for(target) == entries
    assert path.read_text(encoding="utf-8") == stored_text
    snapshot = store.format_for_system_prompt(target)
    assert isinstance(snapshot, str)
    assert snapshot.endswith("\n\n" + "\n\n".join(entries))
    assert "\n§\n" not in snapshot
    assert "═" not in snapshot
    assert store.add(target, "本轮新增内容。")['success'] is True
    assert store.format_for_system_prompt(target) == snapshot


def test_literal_symbol_inside_entry_is_not_removed():
    entries = ["符号 § 是原文内容。", "下一条。"]
    rendered = MemoryStore()._render_block("memory", entries)

    assert entries[0] in rendered
    assert "\n§\n" not in rendered
