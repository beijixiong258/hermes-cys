"""Shared recall deadlines and immutable completed-turn delivery evidence."""
import threading
import time

from agent.memory_manager import MemoryManager
from agent.memory_provider import MemoryProvider


class Provider(MemoryProvider):
    @property
    def name(self):
        return "deadline-test"

    def initialize(self, session_id="", **kwargs):
        pass

    def is_available(self):
        return True

    def get_tool_schemas(self):
        return []


def test_prefetch_passes_outer_deadline_to_opted_in_provider():
    class Bounded(Provider):
        def prefetch(self, query, *, session_id="", deadline=None):
            from agent.auxiliary_client import _current_aux_stream_deadline
            assert _current_aux_stream_deadline() == deadline
            self.deadline = deadline
            return "recalled"

    manager = MemoryManager(external_prefetch_timeout=0.5)
    provider = Bounded()
    manager.add_provider(provider)
    started = time.monotonic()
    assert manager.prefetch_all("a real query", session_id="s") == "recalled"
    assert provider.deadline is not None
    finished = time.monotonic()
    assert started + 0.5 <= provider.deadline <= finished + 0.5


def test_prefetch_keeps_legacy_provider_signature_compatible():
    class Legacy(Provider):
        def prefetch(self, query, *, session_id=""):
            return session_id + ":recalled"

    manager = MemoryManager(external_prefetch_timeout=0.5)
    manager.add_provider(Legacy())
    assert manager.prefetch_all("a real query", session_id="s") == "s:recalled"


def test_completed_turn_messages_are_snapshotted_before_background_sync():
    entered = threading.Event()
    release = threading.Event()

    class Sync(Provider):
        def sync_turn(self, user_content, assistant_content, *, session_id="", messages=None):
            entered.set()
            assert release.wait(timeout=2)
            self.messages = messages

    manager = MemoryManager()
    provider = Sync()
    manager.add_provider(provider)
    messages = [{"role": "user", "content": "turn one", "api_content": "turn one + recall"}]
    try:
        manager.sync_all("turn one", "answer", messages=messages)
        assert entered.wait(timeout=1)
        messages[0]["api_content"] = "rewritten"
        messages.append({"role": "user", "content": "turn two"})
        release.set()
        assert manager.flush_pending(timeout=2)
        assert provider.messages == [
            {"role": "user", "content": "turn one", "api_content": "turn one + recall"}
        ]
    finally:
        release.set()
        manager.shutdown_all()
