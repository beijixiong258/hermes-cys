"""Memory activation must expose the same host LLM as PluginContext."""
import pytest

from plugins.memory import _ProviderCollector


def test_memory_collector_exposes_host_llm(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    collector = _ProviderCollector("memory_llm_contract", register_skills=False)
    context = collector._plugin_context()
    assert collector.llm is context.llm
    assert collector.llm is collector.llm


def test_memory_collector_still_rejects_unknown_attributes():
    collector = _ProviderCollector("memory_llm_contract", register_skills=False)
    with pytest.raises(AttributeError):
        _ = collector.misspelled_capability
