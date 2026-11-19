"""Skill inspection returns documents without activating their execution/setup paths."""
import json
from unittest.mock import Mock

import pytest


def _skill(root, name="lab-guide"):
    skill = root / name
    (skill / "references").mkdir(parents=True)
    text = ("---\nname: lab-guide\ndescription: Laboratory procedure.\n"
            "required_environment_variables: [LAB_SERVICE_TOKEN]\n"
            "required_credential_files: [services/lab.token]\n---\n"
            "# Procedure\nRecord !`printf inspection-must-not-execute` and ${HERMES_SKILL_DIR}.\n")
    (skill / "SKILL.md").write_text(text, encoding="utf-8")
    (skill / "references" / "guide.md").write_text("# Reference\n!`printf linked-must-not-execute`\n", encoding="utf-8")
    return skill, text


def _snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() if p.is_file() else None
            for p in root.rglob("*")}


@pytest.mark.parametrize("source", ["local", "project", "plugin", "unregistered-plugin"])
@pytest.mark.parametrize("file_path", [None, "references/guide.md", "../outside.md"])
def test_registry_inspection_has_no_activation_side_effects(tmp_path, monkeypatch, source, file_path):
    from agent import skill_preprocessing, skill_utils
    from hermes_cli import config, plugins
    from tools import credential_files, env_passthrough, skill_usage, skills_guard, skills_tool
    from tools.registry import registry

    home = tmp_path / "home"
    home.mkdir()
    project = tmp_path / "project"
    (project / ".git").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("TERMINAL_CWD", str(project))
    monkeypatch.chdir(project)
    monkeypatch.setattr(skill_utils, "_PROJECT_QUARANTINE_CACHE", {})
    monkeypatch.setattr(skills_tool, "SKILLS_DIR", home / "skills")
    skill_root = project / ".hermes" / "skills" if source == "project" else home / "skills"
    skill, text = _skill(skill_root)
    (home / "config.yaml").write_text(
        "skills:\n  inline_shell: true\n  trusted_project_dirs: " + json.dumps([str(project)]) + "\n",
        encoding="utf-8")
    manager = plugins.PluginManager()
    if source == "plugin":
        manager._plugin_skills["lab:lab-guide"] = {
            "path": skill / "SKILL.md", "plugin": "lab", "bare_name": "lab-guide"}
    monkeypatch.setattr(plugins, "get_plugin_manager", lambda: manager)
    forbidden = []
    for owner, name in [
        (skill_preprocessing, "run_inline_shell"),
        (skills_tool, "_capture_required_environment_variables"),
        (skills_tool, "load_env"), (credential_files, "register_credential_files"),
        (env_passthrough, "register_env_passthrough"),
        (skill_usage, "bump_view"), (skill_usage, "bump_use"),
        (plugins, "discover_plugins"), (config, "ensure_hermes_home"),
        (skills_guard, "scan_skill_cached"),
    ]:
        guard = Mock(side_effect=AssertionError("inspection invoked " + name))
        monkeypatch.setattr(owner, name, guard)
        forbidden.append(guard)
    before = _snapshot(tmp_path)
    name = "lab:lab-guide" if "plugin" in source else "lab-guide"
    args = {"name": name, "inspect_only": True}
    if file_path is not None:
        args["file_path"] = file_path
    result = json.loads(registry.dispatch("skill_view", args, task_id="inspection"))
    if source == "unregistered-plugin" or file_path == "../outside.md":
        assert result["success"] is False
    else:
        assert result["success"] is True
        expected = text if file_path is None else (skill / file_path).read_text(encoding="utf-8")
        assert expected in result["content"]
        assert "!`printf" in result["content"]
        assert "setup_needed" not in result
        assert result.get("readiness_status") != "available"
    for guard in forbidden:
        guard.assert_not_called()
    assert _snapshot(tmp_path) == before


def test_inspection_is_explicit_and_does_not_suppress_later_normal_loading(tmp_path, monkeypatch):
    from agent import skill_preprocessing
    from tools import skills_tool
    from tools.registry import registry

    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TERMINAL_CWD", str(tmp_path))
    monkeypatch.setattr(skills_tool, "SKILLS_DIR", tmp_path / "skills")
    skill, text = _skill(tmp_path / "skills")
    (tmp_path / "config.yaml").write_text("skills:\n  inline_shell: true\n", encoding="utf-8")
    capture = Mock(return_value={"missing_names": ["LAB_SERVICE_TOKEN"], "setup_skipped": True,
                                 "gateway_setup_hint": None})
    shell = Mock(return_value="RENDERED_BY_NORMAL_LOAD")
    monkeypatch.setattr(skills_tool, "_capture_required_environment_variables", capture)
    monkeypatch.setattr(skill_preprocessing, "run_inline_shell", shell)
    args = {"name": "lab-guide", "inspect_only": True}
    first = json.loads(registry.dispatch("skill_view", args, task_id="inspect-then-load"))
    assert first["content"] == text
    capture.assert_not_called()
    shell.assert_not_called()
    for invalid in ("true", "false", 1, None):
        rejected = json.loads(registry.dispatch("skill_view", {**args, "inspect_only": invalid}))
        assert rejected["success"] is False
    normal = json.loads(registry.dispatch("skill_view", {"name": "lab-guide"}, task_id="inspect-then-load"))
    assert normal["success"] is True
    assert "RENDERED_BY_NORMAL_LOAD" in normal["content"]
    assert str(skill) in normal["content"]
    capture.assert_called_once()
    shell.assert_called_once()
    assert (tmp_path / "skills" / ".usage.json").is_file()
    # A normal view must not replace the raw-inspection response with a dedup stub.
    again = json.loads(registry.dispatch("skill_view", args, task_id="inspect-then-load"))
    assert again["content"] == text
    assert capture.call_count == shell.call_count == 1


@pytest.mark.parametrize("source", ["local", "project", "plugin"])
def test_inspection_metadata_is_content_blind_and_rejects_link_escape(tmp_path, monkeypatch, source):
    from pathlib import Path
    from hermes_cli import plugins
    from tools import skills_tool
    from agent import skill_utils

    home = tmp_path / "home"
    home.mkdir()
    project = tmp_path / "project"
    (project / ".git").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("TERMINAL_CWD", str(project))
    monkeypatch.chdir(project)
    monkeypatch.setattr(skills_tool, "SKILLS_DIR", home / "skills")
    root = project / ".hermes" / "skills" if source == "project" else home / "skills"
    skill, _ = _skill(root)
    (home / "config.yaml").write_text(
        "skills:\n  trusted_project_dirs: " + json.dumps([str(project)]) + "\n", encoding="utf-8")
    manager = plugins.PluginManager()
    if source == "plugin":
        manager._plugin_skills["lab:lab-guide"] = {
            "path": skill / "SKILL.md", "plugin": "lab", "bare_name": "lab-guide"}
    monkeypatch.setattr(plugins, "get_plugin_manager", lambda: manager)
    original_read_text = Path.read_text
    forbidden_reads = []
    def metadata_read(path, *args, **kwargs):
        if path.name != "config.yaml":
            forbidden_reads.append(str(path))
            raise AssertionError("Resolver read document content")
        return original_read_text(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", metadata_read)
    for owner, name in [(skills_tool, "_read_skill_text"), (skills_tool, "_safe_frontmatter"),
                        (plugins, "discover_plugins"), (skill_utils, "is_quarantined_project_skill")]:
        monkeypatch.setattr(owner, name, Mock(side_effect=AssertionError("Not metadata-only")))
    name = "lab:lab-guide" if source == "plugin" else "lab-guide"
    targets = skills_tool.resolve_skill_inspection_targets(name, "references/guide.md")
    assert targets["main_path"] == str((skill / "SKILL.md").resolve())
    assert targets["target_path"] == str((skill / "references" / "guide.md").resolve())
    assert targets["root"] == str(skill.resolve())
    assert targets["resolved_paths"] == {"name": targets["main_path"], "file_path": targets["target_path"]}
    assert not forbidden_reads
    outside = tmp_path / "outside.md"
    outside.write_text("PRIVATE_OUTSIDE_DOCUMENT", encoding="utf-8")
    (skill / "references" / "outside.md").symlink_to(outside)
    with pytest.raises(ValueError, match="escapes"):
        skills_tool.resolve_skill_inspection_targets(name, "references/outside.md")
    with pytest.raises(ValueError, match="traversal"):
        skills_tool.resolve_skill_inspection_targets(name, "../outside.md")
    assert not forbidden_reads


def test_inspection_skips_updated_pm_dependency_and_review_paths(tmp_path, monkeypatch):
    import sys
    from types import ModuleType
    from tools import skills_tool, skills_tool_plugin

    skill, text = _skill(tmp_path / "skills")
    text = text.replace("description: Laboratory procedure.\n",
                        "description: Laboratory procedure.\ndeps: [example-pm-dependency]\n")
    (skill / "SKILL.md").write_text(text, encoding="utf-8")
    monkeypatch.setattr(skills_tool, "skill_search_dirs", lambda: ([(1, skill.parent)], skill.parent))
    monkeypatch.setattr(skills_tool, "_is_skill_disabled", lambda *a, **kw: False)
    forbidden = Mock(side_effect=AssertionError("Inspection activated a runtime path"))
    monkeypatch.setattr(skills_tool, "_skill_readiness", forbidden)
    monkeypatch.setattr(skills_tool, "_mark_background_review_read", forbidden)
    monkeypatch.setattr(skills_tool_plugin, "_mark_background_review_read", forbidden)
    pm_stub = ModuleType("pm")
    pm_stub.ensure = forbidden
    monkeypatch.setitem(sys.modules, "pm", pm_stub)

    main = json.loads(skills_tool.skill_view("lab-guide", inspect_only=True))
    linked = json.loads(skills_tool.skill_view(
        "lab-guide", file_path="references/guide.md", inspect_only=True))

    assert main["success"] is linked["success"] is True
    assert main["inspect_only"] is linked["inspect_only"] is True
    assert main["readiness_checked"] is linked["readiness_checked"] is False
    forbidden.assert_not_called()


def test_metadata_inspection_does_not_hash_same_tier_candidates(tmp_path, monkeypatch):
    from pathlib import Path
    from tools import skills_tool

    roots = [tmp_path / "a", tmp_path / "b"]
    for root in roots:
        package = root / "duplicate"
        package.mkdir(parents=True)
        (package / "SKILL.md").write_text("unreviewed content\n", encoding="utf-8")
    monkeypatch.setattr(skills_tool, "skill_search_dirs", lambda: (
        [(0, root) for root in roots], tmp_path / "home"))
    forbidden = Mock(side_effect=AssertionError("Resolver read unreviewed content"))
    monkeypatch.setattr(Path, "read_text", forbidden)
    monkeypatch.setattr(Path, "read_bytes", forbidden)

    with pytest.raises(ValueError, match="Ambiguous"):
        skills_tool.resolve_skill_inspection_targets("duplicate")
    forbidden.assert_not_called()


def test_inspection_target_and_read_share_content_blind_directory_lookup(tmp_path, monkeypatch):
    from tools import skills_tool

    root = tmp_path / "skills"
    direct = root / "safe-target"
    alias = root / "other-directory"
    direct.mkdir(parents=True)
    alias.mkdir()
    direct_text = "---\nname: safe-target\n---\nDirectory-owned document.\n"
    (direct / "SKILL.md").write_text(direct_text, encoding="utf-8")
    (alias / "SKILL.md").write_text(
        "---\nname: safe-target\n---\nFrontmatter-only alias.\n", encoding="utf-8")
    monkeypatch.setattr(skills_tool, "skill_search_dirs", lambda: ([(1, root)], root))
    monkeypatch.setattr(skills_tool, "_is_skill_disabled", lambda *a, **kw: False)

    targets = skills_tool.resolve_skill_inspection_targets("safe-target")
    inspected = json.loads(skills_tool.skill_view("safe-target", inspect_only=True))
    normal = json.loads(skills_tool.skill_view("safe-target"))

    assert targets["main_path"] == str((direct / "SKILL.md").resolve())
    assert inspected["success"] is True
    assert inspected["content"] == direct_text
    assert normal["success"] is False
    assert "Ambiguous" in normal["error"]
