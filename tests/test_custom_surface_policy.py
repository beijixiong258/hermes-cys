"""Executable acceptance criteria for the customized distribution's compact surface.

Keep the official implementations; test discovery, raw schemas and dispatch rather
than accepting a hidden UI row or an initially empty registry as proof.
"""
import json
from types import SimpleNamespace

import pytest

BLOCKED = {
    "video", "video_gen", "x_search", "image_gen", "tts", "homeassistant", "spotify", "yuanbao",
    "a2a", "context_engine", "hermes-homeassistant", "hermes-yuanbao", "hermes-a2a",
}
CORE = {
    "web_search", "web_extract", "vision_analyze",
}


def test_real_discovery_schemas_and_dispatch_keep_the_boundary():
    import model_tools
    from tools.registry import discover_builtin_tools, registry
    from toolsets import get_toolset_names, resolve_toolset, validate_toolset

    imported = discover_builtin_tools()
    assert not set(imported) & {
        "tools.video_generation_tool", "tools.homeassistant_tool",
        "tools.x_search_tool", "tools.yuanbao_tools", "tools.xai_video_tools",
        "tools.image_generation_tool", "tools.tts_tool",
    }
    registered = registry.get_tool_to_toolset_map()
    assert registered  # No vacuous success from an empty registry.
    assert CORE <= registered.keys()
    assert not BLOCKED & set(registered.values())
    assert not BLOCKED & set(get_toolset_names())
    for name in BLOCKED:
        assert resolve_toolset(name) == []
        assert not validate_toolset(name)
    schemas = model_tools.get_tool_definitions(
        enabled_toolsets=["file", "terminal", *sorted(BLOCKED)],
        quiet_mode=True, skip_tool_search_assembly=True,
    )
    names = {row["function"]["name"] for row in schemas}
    assert "read_file" in names and "terminal" in names
    for name in ("video_analyze", "video_generate", "x_search", "ha_list_entities",
                 "spotify_search", "yb_send_dm", "a2a_call", "image_generate", "text_to_speech"):
        assert name not in registered and name not in names
        assert "Unknown tool" in json.loads(registry.dispatch(name, {}))["error"]


def test_direct_registration_cannot_reintroduce_removed_tools():
    from tools.registry import ToolRegistry
    registry = ToolRegistry()
    called = []

    def handler(args, **kwargs):
        called.append(args)
        return json.dumps({"ok": True})

    for toolset in BLOCKED:
        name = "test_custom_" + toolset
        registry.register(name, toolset, {"name": name}, handler)
        assert registry.get_entry(name) is None
    registry.register("video_analyze", "ordinary", {"name": "video_analyze"}, handler)
    assert registry.get_entry("video_analyze") is None
    registry.register("test_custom_allowed", "ordinary", {"name": "test_custom_allowed"}, handler)
    assert json.loads(registry.dispatch("test_custom_allowed", {})) == {"ok": True}
    assert called == [{}]


@pytest.mark.parametrize("platform", ["cli", "cron", "telegram", "weixin"])
def test_credentials_and_old_config_cannot_restore_removed_toolsets(monkeypatch, platform):
    from hermes_cli.tools_config import _get_platform_tools
    monkeypatch.setenv("HASS_TOKEN", "local-test-placeholder-not-a-real-credential")
    monkeypatch.setenv("XAI_API_KEY", "local-test-placeholder-not-a-real-credential")
    for selected in (None, ["hermes-cli", *sorted(BLOCKED)], sorted(BLOCKED)):
        config = {"context": {"engine": "custom-engine"}}
        if selected is not None:
            config["platform_toolsets"] = {platform: selected}
        assert not BLOCKED & _get_platform_tools(config, platform)


def test_plugin_catalog_matches_loader_without_reactivating_removed_provider_families():
    from hermes_cli.plugins_discovery import collect_directory_manifests
    from hermes_cli.plugins_cmd import _discover_all_plugins
    manifests = collect_directory_manifests()
    runtime_keys = {m.key for m in manifests if m.source == "bundled"}
    ui_keys = {entry[5] for entry in _discover_all_plugins() if entry[3] == "bundled"}
    for keys in (runtime_keys, ui_keys):
        assert keys
        assert not {"platforms/a2a", "platforms/homeassistant", "platforms/yuanbao", "spotify"} & keys
        assert not any(k.startswith(("video_gen/", "image_gen/")) for k in keys)
        assert "web/firecrawl" in keys


def test_config_and_dashboard_catalogs_exclude_removed_capabilities():
    from hermes_cli.tools_config import _get_effective_configurable_toolsets, TOOL_CATEGORIES
    from hermes_cli.web_server_messaging import _messaging_platform_catalog
    from hermes_cli.gateway import _all_platforms
    from hermes_cli.platforms import get_all_platforms
    effective = {row[0] for row in _get_effective_configurable_toolsets()}
    assert {"vision", "memory", "terminal", "web"} <= effective
    assert not (BLOCKED | {"stt"}) & effective
    assert not (BLOCKED | {"stt"}) & TOOL_CATEGORIES.keys()
    catalogs = (
        {row["id"] for row in _messaging_platform_catalog()},
        {row["key"] for row in _all_platforms()},
        set(get_all_platforms()),
    )
    for names in catalogs:
        assert "telegram" in names
        assert not {"homeassistant", "yuanbao", "a2a"} & names


def test_gateway_rejects_removed_platforms_before_adapter_instantiation():
    from gateway.config import GatewayConfig, PlatformConfig
    from gateway.run_adapters import GatewayAdapterLifecycleMixin
    from gateway.platform_registry import PlatformRegistry, PlatformEntry
    reg = PlatformRegistry()
    for name in ("yuanbao", "homeassistant", "a2a"):
        reg.register(PlatformEntry(name=name, label=name, adapter_factory=lambda c: None, check_fn=lambda: True))
        reg.register_deferred(name, lambda: pytest.fail("removed adapter must never be imported"))
        assert not reg.is_registered(name)
        assert reg.get(name) is None
        assert GatewayAdapterLifecycleMixin._instantiate_adapter(
            object(), SimpleNamespace(value=name), SimpleNamespace(extra={})
        ) is None
    config = GatewayConfig()
    for platform in (SimpleNamespace(value=name) for name in ("yuanbao", "homeassistant", "a2a")):
        assert not config._is_platform_connected(platform, PlatformConfig(enabled=True, token="test-only"))
    reg.register(PlatformEntry(name="custom_allowed_platform", label="Allowed", adapter_factory=lambda c: None, check_fn=lambda: True))
    assert reg.is_registered("custom_allowed_platform")


def test_export_slash_command_is_removed_but_profile_export_api_remains():
    from hermes_cli.commands import resolve_command
    from hermes_cli import cli_commands_mixin

    assert resolve_command("export") is None
    assert not hasattr(cli_commands_mixin.CLICommandsMixin, "_handle_export_command")


def test_stt_defaults_off_but_official_explicit_opt_in_still_works():
    from gateway.config import GatewayConfig
    from hermes_cli.config_defaults import DEFAULT_CONFIG
    assert DEFAULT_CONFIG["stt"]["enabled"] is False
    assert GatewayConfig().stt_enabled is False
    assert GatewayConfig.from_dict({}).stt_enabled is False
    assert GatewayConfig.from_dict({"stt": {"enabled": False}}).stt_enabled is False
    assert GatewayConfig.from_dict({"stt": {"enabled": True}}).stt_enabled is True


def test_context_plugin_loader_is_disabled_without_removing_builtin_compressor(monkeypatch):
    from plugins import context_engine
    from agent.context_compressor import ContextCompressor
    from hermes_cli.config_defaults import DEFAULT_CONFIG
    monkeypatch.setattr(context_engine._loader, "iter_plugin_dirs", lambda *a: pytest.fail("plugin scan must not run"))
    assert context_engine.discover_context_engines() == []
    assert context_engine.load_context_engine("removed-engine") is None
    assert ContextCompressor is not None
    assert DEFAULT_CONFIG["context"]["engine"] == "compressor"


def test_portable_skill_only_plugins_keep_native_discovery_and_listing(tmp_path, monkeypatch):
    """The custom deny-list must not undo upstream portable plugin.json support."""
    from hermes_cli import plugins, plugins_cmd
    from hermes_cli.agent_plugins import PLUGIN_SCHEMA_V1
    from hermes_cli.plugins_discovery import collect_directory_manifests

    bundled = tmp_path / "bundled"
    plugin = bundled / "portable-surface"
    skill = plugin / "skills" / "guide"
    skill.mkdir(parents=True)
    (plugin / "plugin.json").write_text(json.dumps({
        "$schema": PLUGIN_SCHEMA_V1, "name": "portable-surface", "version": "1.0.0",
        "description": "Portable skill-only surface fixture",
    }), encoding="utf-8")
    (skill / "SKILL.md").write_text(
        "---\nname: guide\ndescription: A portable guide.\n---\nUse this guide.\n", encoding="utf-8")
    monkeypatch.setattr(plugins, "get_bundled_plugins_dir", lambda: bundled)
    monkeypatch.setattr(plugins_cmd, "_plugins_dir", lambda: tmp_path / "no-user-plugins")

    manifests = [m for m in collect_directory_manifests() if m.source == "bundled"]
    assert len(manifests) == 1
    assert manifests[0].name == "portable-surface"
    assert manifests[0].portable is True
    entries = [row for row in plugins_cmd._discover_all_plugins() if row[3] == "bundled"]
    assert [(row[0], row[5]) for row in entries] == [("portable-surface", "portable-surface")]


def test_context_engine_provider_picker_is_not_exposed():
    from hermes_cli.plugins_cmd import _provider_categories
    assert [row[0] for row in _provider_categories()] == ["Memory Provider"]
