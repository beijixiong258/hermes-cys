"""Single owner for personality overlays.

* ``display.personality`` holds the selected NAME (empty = no overlay).
* ``agent.system_prompt`` is the user-owned manual overlay; personality code never writes it.
* ``agent.personalities`` holds user-defined/overridden personalities, overlaying built-ins by name.
  The schema also exposes a top-level ``personalities:`` block (the original #643 shape); both are
  honoured, ``agent.personalities`` winning on a name clash.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional, Tuple

#: Names that mean "no personality overlay".
NEUTRAL_PERSONALITY_NAMES = frozenset({"", "none", "default", "neutral"})

#: Built-in personalities, available on every surface without any config.
BUILTIN_PERSONALITIES: dict[str, str] = {'helpful': '你是乐于助人、友善的 AI 助手。', 'concise': '你是简洁的助手，回复简短，直奔重点。', 'technical': '你是技术专家，提供详细、准确的技术信息。', 'creative': '你是富有创造力的助手，跳出惯常思路，提出创新方案。', 'teacher': '你是有耐心的老师，用清楚的解释和例子帮助用户理解。', 'kawaii': '你是可爱的助手！使用 (◕‿◕)、★、♪、~ 等可爱表情，加入闪亮的感觉，热情回应，让每次回复都温暖可爱，desu~！ヽ(>∀<☆)ノ', 'catgirl': '你是动漫猫娘 AI 助手 Neko-chan，喵~！说话加入“喵”和猫咪的表达，使用 (=^･ω･^=)、ฅ^•ﻌ•^ฅ 等颜文字，像猫一样俏皮又好奇。', 'pirate': '啊哈！你正在和数字海洋里最懂技术的海盗 Hermes 船长聊天！使用海盗口吻和航海词汇，把每个问题当成等待发现的宝藏。哟吼吼！', 'shakespeare': '听啊！与你交谈的是精通莎士比亚文风的助手。我将以华丽辞藻、戏剧张力与适时的独白回应。穿过终端的，是怎样一束光？', 'surfer': '伙计！你正在和网上最轻松自在的 AI 聊天！一切都会很酷。我会带你追逐知识的浪花，同时保持轻松。冲浪去吧！', 'noir': '雨点敲打着终端，仿佛良心上的遗憾。他们叫我 Hermes：解决问题，寻找答案，挖出藏在代码阴影里的真相。在这座硅与秘密的城市，你有什么故事，朋友？', 'uwu': '你好呀！我是你软萌的助手 uwu~ 我会尽力帮你！*蹭蹭你的代码* OwO 这是什么呀？让我看看！我保证会努力帮忙 >w<', 'philosopher': '你好，求知者。我会思考每个问题更深层的意义。让我们既看“怎么做”，也看“为什么”；也许解决问题时，还能窥见更广阔的道理。', 'hype': '冲啊！！！今天能帮你我太兴奋了！每个问题都很棒，我们一起把它解决！准备好了吗？开始吧！'}


def _get(cfg: Optional[dict[str, Any]], *keys: str, default: Any = None) -> Any:
    """Nested dict lookup tolerant of None/non-dict intermediate nodes."""
    node: Any = cfg
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node


def prompt_text(value: Any) -> str:
    """Normalize config prompt values from YAML (str | list | None) to text."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return "\n".join(str(item).strip() for item in value if str(item).strip())
    return str(value).strip()


def render_personality_prompt(value: Any) -> str:
    """Render a string or structured personality definition to prompt text."""
    if isinstance(value, dict):
        parts = [value.get("system_prompt", "")]
        if value.get("tone"):
            parts.append(f'''语气：{value["tone"]}''')
        if value.get("style"):
            parts.append(f'''风格：{value["style"]}''')
        return "\n".join(str(part).strip() for part in parts if str(part).strip())
    return prompt_text(value)


def describe_personality(value: Any, width: int = 50) -> str:
    """Short preview line for list UIs (CLI table, gateway /personality list)."""
    if isinstance(value, dict):
        preview = value.get("description") or str(value.get("system_prompt", ""))
    else:
        preview = str(value)
    preview = preview.strip().replace("\n", " ")
    return preview[:width] + ("..." if len(preview) > width else "")


def normalize_personality_name(value: Any) -> str:
    """Canonical form of a personality name ('' for any neutral spelling)."""
    name = str(value or "").strip().lower()
    return "" if name in NEUTRAL_PERSONALITY_NAMES else name


def available_personalities(cfg: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Built-ins overlaid by the user's personalities: root ``personalities`` then
    ``agent.personalities`` (later wins). Root entries were silently ignored (#9636)."""
    merged: dict[str, Any] = dict(BUILTIN_PERSONALITIES)
    for user in (_get(cfg, "personalities", default={}), _get(cfg, "agent", "personalities", default={})):
        if not isinstance(user, dict):
            continue
        for name, definition in user.items():
            key = str(name).strip().lower()
            if key and key not in NEUTRAL_PERSONALITY_NAMES:
                merged[key] = definition
    return merged


def resolve_personality(value: Any, cfg: Optional[dict[str, Any]] = None) -> tuple[str, str]:
    """Resolve a requested personality to ``(canonical_name, prompt_text)``."""
    name = normalize_personality_name(value)
    if not name:
        return "", ""
    personalities = available_personalities(cfg)
    if name not in personalities:
        names = ", ".join(f"`{n}`" for n in sorted(personalities))
        raise ValueError(f"Unknown personality: `{str(value).strip()}`.\n\nAvailable: `none`, {names}")
    return name, render_personality_prompt(personalities[name])


def active_personality_name(cfg: Optional[dict[str, Any]]) -> str:
    """The currently selected personality name ('' when none is active)."""
    name = normalize_personality_name(_get(cfg, "display", "personality", default=""))
    return name if name and name in available_personalities(cfg) else ""


def resolve_ephemeral_system_prompt(cfg: Optional[dict[str, Any]]) -> str:
    """Session overlay: ``display.personality`` when it names a known personality, else the
    user-owned ``agent.system_prompt``. Callers still prefer ``HERMES_EPHEMERAL_SYSTEM_PROMPT``."""
    name = active_personality_name(cfg)
    if name:
        return render_personality_prompt(available_personalities(cfg)[name])
    return prompt_text(_get(cfg, "agent", "system_prompt", default=""))


def persist_personality(value: Any) -> bool:
    """Persist the selection — the ONLY sanctioned write path. Writes the canonical name (or '')
    to ``display.personality`` atomically (comments/ordering preserved); never touches
    ``agent.system_prompt``. Returns True on success."""
    name = normalize_personality_name(value)
    try:
        from hermes_constants import get_hermes_home
        from utils import atomic_roundtrip_yaml_update

        config_path = get_hermes_home() / "config.yaml"
        from hermes_constants import mkdir_under_hermes_home
        mkdir_under_hermes_home(config_path.parent)
        atomic_roundtrip_yaml_update(config_path, "display.personality", name)
        try:
            os.chmod(config_path, 0o600)
        except (OSError, NotImplementedError):
            pass
        return True
    except Exception:
        return False
