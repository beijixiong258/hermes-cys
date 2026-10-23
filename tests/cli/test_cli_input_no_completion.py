"""All classic CLI prompts share a candidate-free composer."""

import asyncio

import pytest


@pytest.fixture
def cli_editor(monkeypatch):
    from cli import HermesCLI

    monkeypatch.setenv("HERMES_DEFER_AGENT_STARTUP", "1")
    cli = HermesCLI(
        model="fixture", provider="openai-compat", api_key="fixture",
        base_url="http://127.0.0.1:1/v1",
    )
    cli._tui_init_run_state()
    editor = cli._tui_build_input_area()
    cli._input_area = editor
    return cli, editor


@pytest.mark.parametrize("prompt_state", [
    None, "_clarify_state", "_sudo_state", "_secret_state", "_approval_state",
    "_slash_confirm_state", "_model_picker_state", "_command_palette_state",
], ids=["chat", "clarify", "sudo", "secret", "approval", "confirm", "model", "palette"])
def test_shared_prompt_has_no_completion_or_ghost_suggestions(cli_editor, prompt_state):
    cli, editor = cli_editor
    if prompt_state:
        setattr(cli, prompt_state, {"active": True})

    from prompt_toolkit.completion import CompleteEvent
    from prompt_toolkit.document import Document

    assert not list(editor.buffer.completer.get_completions(
        Document("/"), CompleteEvent(completion_requested=True),
    ))
    editor.buffer.history.append_string("ordinary text from history")
    assert editor.buffer.auto_suggest.get_suggestion(
        editor.buffer, Document("ordinary"),
    ) is None
    assert not editor.buffer.complete_while_typing()
    if prompt_state in {"_sudo_state", "_secret_state"}:
        from prompt_toolkit.layout.processors import ConditionalProcessor, PasswordProcessor

        assert any(
            isinstance(processor, ConditionalProcessor)
            and isinstance(processor.processor, PasswordProcessor)
            and processor.filter()
            for processor in editor.control.input_processors
        )


def test_tab_never_accepts_candidates_and_history_remains_available(cli_editor):
    from prompt_toolkit.application import Application
    from prompt_toolkit.auto_suggest import Suggestion
    from prompt_toolkit.document import Document
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.layout import Layout
    from prompt_toolkit.output import DummyOutput

    cli, editor = cli_editor
    editor.buffer.history.append_string("manually recalled history")

    async def run():
        with create_pipe_input() as pipe:
            app = Application(
                layout=Layout(editor), key_bindings=cli._tui_build_key_bindings(),
                input=pipe, output=DummyOutput(),
            )
            painted = asyncio.Event()
            app.after_render += lambda _: painted.set()
            processed = asyncio.Event()
            app.key_processor.after_key_press += lambda _: processed.set()
            task = asyncio.create_task(app.run_async())
            await asyncio.wait_for(painted.wait(), 3)
            try:
                for text in ("/mo", "@file", "./path", "ordinary text"):
                    editor.buffer.document = Document(text, len(text))
                    # Even a stale suggestion must not be accepted by the Tab binding.
                    editor.buffer.suggestion = Suggestion(" unwanted candidate")
                    processed.clear()
                    pipe.send_text("\t")
                    await asyncio.wait_for(processed.wait(), 3)
                    assert editor.text == text

                editor.buffer.reset()
                editor.buffer.load_history_if_not_yet_loaded()
                await editor.buffer._load_history_task
                processed.clear()
                pipe.send_text("\x1b[A")
                await asyncio.wait_for(processed.wait(), 3)
                assert editor.text == "manually recalled history"
            finally:
                app.exit()
                await task

    asyncio.run(run())
