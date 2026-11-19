"""Built-in capability boundaries for the customized Hermes distribution.

The official implementations remain in the tree for update compatibility and manual
recovery, but these capabilities are not discovered or exposed by this distribution.
"""

DISABLED_BUILTIN_TOOLSETS = frozenset({
    "video", "video_gen", "x_search", "image_gen", "tts",
    "homeassistant", "spotify", "yuanbao", "a2a",
    "context_engine", "hermes-homeassistant", "hermes-yuanbao", "hermes-a2a",
})

DISABLED_BUILTIN_TOOLS = frozenset({
    "video_analyze", "video_generate", "xai_video_edit", "xai_video_extend",
    "x_search", "image_generate", "text_to_speech",
    "ha_list_entities", "ha_get_state", "ha_list_services", "ha_call_service",
    "spotify_playback", "spotify_devices", "spotify_queue", "spotify_search",
    "spotify_playlists", "spotify_albums", "spotify_library",
    "yb_query_group_info", "yb_query_group_members", "yb_send_dm",
    "yb_search_sticker", "yb_send_sticker",
    "a2a_discover", "a2a_call", "a2a_list", "a2a_history", "a2a_orchestrate",
})

DISABLED_BUILTIN_PLUGIN_PATHS = frozenset({
    "platforms/a2a", "platforms/homeassistant", "platforms/yuanbao", "a2a", "homeassistant", "yuanbao",
    "spotify", "video_gen", "image_gen",
})

DISABLED_BUILTIN_PLATFORMS = frozenset({"homeassistant", "yuanbao", "a2a"})
DISABLED_CONFIG_TOOLSETS = DISABLED_BUILTIN_TOOLSETS | {"stt"}
DISABLED_TOOL_MODULES = frozenset({
    "tools.homeassistant_tool", "tools.yuanbao_tools", "tools.x_search_tool",
    "tools.video_generation_tool", "tools.xai_video_tools", "tools.flux3_video_tool",
    "tools.image_generation_tool", "tools.tts_tool",
})


def is_disabled_plugin_path(prefix: str, name: str) -> bool:
    """Return whether a bundled plugin path belongs to a disabled capability."""
    path = "/".join(part for part in (prefix, name) if part)
    return path in DISABLED_BUILTIN_PLUGIN_PATHS or any(
        path.startswith(disabled + "/") for disabled in DISABLED_BUILTIN_PLUGIN_PATHS
    )
