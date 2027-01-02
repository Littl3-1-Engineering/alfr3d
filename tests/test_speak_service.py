import os
import tempfile
from unittest.mock import patch, MagicMock
import pytest
from services.service_speak.app import (
    process_speak_message,
    cleanup_old_audio,
    normalize_pronunciation,
    consume_speak,
    touch_heartbeat,
    KAFKA_CONSUMER_RETRY_INITIAL_SECONDS,
)


class TestSpeakService:
    def _patch_pipeline(self, **kwargs):
        """Patch the DB/personality pipeline used by process_speak_message."""
        import contextlib
        from contextlib import ExitStack

        defaults = {
            "get_mute_state": lambda: (False, False),
            "track_speak_text": MagicMock(),
            "get_blended_personality": lambda: {"name": "test", "mood": "happy", "blended": {}},
            "get_claude_config": lambda: {},
            "get_quips_for_environment": lambda: [],
            "send_personality_state": MagicMock(),
        }
        defaults.update(kwargs)

        @contextlib.contextmanager
        def _patched():
            with ExitStack() as stack:
                for name, value in defaults.items():
                    stack.enter_context(patch(f"services.service_speak.app.{name}", value))
                yield

        return _patched()

    def test_empty_house_without_deck_relay_generates_nothing(self):
        """Scenario 1: nobody home and no Deck relay available -> no audio at all."""
        with patch("services.service_speak.app.generate_tts") as mock_generate:
            with patch("services.service_speak.app.send_event") as mock_send:
                with patch(
                    "services.service_speak.app.db_utils.deck_relay_available", return_value=False
                ):
                    with self._patch_pipeline(get_mute_state=lambda: (False, True)):
                        message = MagicMock()
                        message.value = "Test message"
                        process_speak_message(message)

                mock_generate.assert_not_called()
                mock_send.assert_not_called()

    def test_empty_house_with_deck_relay_still_emits(self):
        """Scenario 2: nobody home but a Deck relay is on -> audio event is emitted."""
        with patch("services.service_speak.app.generate_tts") as mock_generate:
            with patch("services.service_speak.app.send_event") as mock_send:
                mock_generate.return_value = "test.mp3"
                with patch(
                    "services.service_speak.app.db_utils.deck_relay_available", return_value=True
                ):
                    with self._patch_pipeline(get_mute_state=lambda: (False, True)):
                        message = MagicMock()
                        message.value = "Test message"
                        process_speak_message(message)

                mock_generate.assert_called_once()
                mock_send.assert_called_once()

    def test_process_speak_message_string(self):
        """Test processing string message"""
        with patch("services.service_speak.app.generate_tts") as mock_generate:
            with patch("services.service_speak.app.send_event") as mock_send:
                mock_generate.return_value = "test.mp3"

                with self._patch_pipeline():
                    message = MagicMock()
                    message.value = "Test message"

                    process_speak_message(message)

                    mock_generate.assert_called_once_with("Test message")
                    mock_send.assert_called_once()

    def test_process_speak_message_bytes(self):
        """Test processing bytes message"""
        with patch("services.service_speak.app.generate_tts") as mock_generate:
            with patch("services.service_speak.app.send_event") as mock_send:
                mock_generate.return_value = "test.mp3"

                with self._patch_pipeline():
                    message = MagicMock()
                    message.value = b"Test message"

                    process_speak_message(message)

                    mock_generate.assert_called_once_with("Test message")
                    mock_send.assert_called_once()

    def test_process_speak_message_llm_success(self):
        """Claude success -> LLM text is spoken"""
        with patch("services.service_speak.app.generate_tts") as mock_generate:
            with patch("services.service_speak.app.send_event"):
                mock_generate.return_value = "test.mp3"

                with self._patch_pipeline(
                    get_claude_config=lambda: {
                        "api_key": "sk-test",  # pragma: allowlist secret
                        "usage_limit": 10,
                        "model": "claude-haiku-4-5-20251001",
                    },
                    call_claude_haiku=lambda *args: "LLM enhanced response",
                ):
                    message = MagicMock()
                    message.value = "Test message"

                    process_speak_message(message)

                    mock_generate.assert_called_once_with("LLM enhanced response")

    def test_process_speak_message_llm_failure_speaks_original(self):
        """Claude failure -> original text spoken, no quip swap"""
        with patch("services.service_speak.app.generate_tts") as mock_generate:
            with patch("services.service_speak.app.send_event"):
                mock_generate.return_value = "test.mp3"

                with self._patch_pipeline(
                    get_claude_config=lambda: {
                        "api_key": "sk-test",  # pragma: allowlist secret
                        "usage_limit": 10,
                        "model": "claude-haiku-4-5-20251001",
                    },
                    call_claude_haiku=lambda *args: None,
                    get_quips_for_environment=lambda: [{"type": "smart", "quips": "random quip"}],
                ):
                    message = MagicMock()
                    message.value = "Test message"

                    process_speak_message(message)

                    mock_generate.assert_called_once_with("Test message")

    def test_process_speak_message_no_key_uses_quip_when_gate_hits(self):
        """No API key + quip gate rolls a hit -> personality quip spoken"""
        with patch("services.service_speak.app.generate_tts") as mock_generate:
            with patch("services.service_speak.app.send_event"):
                with patch("services.service_speak.app.random.randint", return_value=1):
                    mock_generate.return_value = "test.mp3"

                    with self._patch_pipeline(
                        get_claude_config=lambda: {},
                        get_quips_for_environment=lambda: [
                            {"type": "smart", "quips": "random quip"}
                        ],
                        select_quip_by_traits=lambda quips, traits: "random quip",
                    ):
                        message = MagicMock()
                        message.value = "Test message"

                        process_speak_message(message)

                        mock_generate.assert_called_once_with("random quip")

    def test_process_speak_message_no_key_speaks_original_when_gate_misses(self):
        """No API key + quip gate rolls a miss -> original text spoken, no quip swap"""
        with patch("services.service_speak.app.generate_tts") as mock_generate:
            with patch("services.service_speak.app.send_event"):
                with patch("services.service_speak.app.random.randint", return_value=2):
                    mock_generate.return_value = "test.mp3"

                    with self._patch_pipeline(
                        get_claude_config=lambda: {},
                        get_quips_for_environment=lambda: [
                            {"type": "smart", "quips": "random quip"}
                        ],
                        select_quip_by_traits=lambda quips, traits: "random quip",
                    ):
                        message = MagicMock()
                        message.value = "Test message"

                        process_speak_message(message)

                        mock_generate.assert_called_once_with("Test message")

    def test_cleanup_old_audio(self, tmp_path):
        """Old speech goes whatever voice wrote it; recent speech and other files stay."""
        import time

        old = [tmp_path / "speech_old.mp3", tmp_path / "speech_old.wav"]
        kept = [tmp_path / "speech_new.wav", tmp_path / "other.txt"]
        for path in old + kept:
            path.write_text("x")
        six_minutes_ago = time.time() - 6 * 60
        for path in old + kept[1:]:
            os.utime(path, (six_minutes_ago, six_minutes_ago))

        with patch("services.service_speak.app.AUDIO_STORAGE_PATH", str(tmp_path)), patch(
            "services.service_speak.app.AUDIO_RETENTION_MINUTES", 5
        ):
            cleanup_old_audio()

        assert not any(path.exists() for path in old)
        assert all(path.exists() for path in kept)

    def test_no_working_voice_is_reported(self):
        with patch("services.service_speak.app.generate_tts", return_value=None), patch(
            "services.service_speak.app.send_event"
        ) as mock_send, self._patch_pipeline():
            message = MagicMock()
            message.value = "Test message"
            process_speak_message(message)

        mock_send.assert_called_once()
        assert mock_send.call_args.args[0] == "warning"

    def test_normalize_pronunciation_replaces_leetspeak_name(self):
        """Test that the leetspeak 'alfr3d' is rewritten to 'Alfred' for TTS."""
        assert normalize_pronunciation("ALFR3D just started") == "Alfred just started"
        assert normalize_pronunciation("alfr3d is online") == "Alfred is online"
        assert normalize_pronunciation("Ask ALFR3D anything") == "Ask Alfred anything"

    def test_normalize_pronunciation_respects_word_boundaries(self):
        """Test that only the standalone word is rewritten, not substrings."""
        assert normalize_pronunciation("not-alfr3d-related") == "not-Alfred-related"
        assert normalize_pronunciation("alfr3dsomething") == "alfr3dsomething"


class TestHeartbeatAndConsumerRetry:
    def test_touch_heartbeat_writes_current_time(self):
        import time

        with tempfile.TemporaryDirectory() as temp_dir:
            heartbeat_path = os.path.join(temp_dir, "heartbeat")
            with patch("services.service_speak.app.HEARTBEAT_PATH", heartbeat_path):
                before = time.time()
                touch_heartbeat()
                after = time.time()

                with open(heartbeat_path) as f:
                    written = float(f.read())

                assert before <= written <= after

    def test_consume_speak_retries_with_backoff_and_touches_heartbeat_on_failure(self):
        """A broker that's unreachable (e.g. not healthy yet at boot) must not kill the
        consumer thread outright - it should back off and keep retrying, touching the
        heartbeat each attempt so main()'s watchdog doesn't mistake it for a hang."""
        sleep_calls = []

        def fake_sleep(seconds):
            sleep_calls.append(seconds)
            if len(sleep_calls) >= 3:
                raise RuntimeError("stop-test-loop")

        with patch(
            "services.service_speak.app.KafkaConsumer", side_effect=Exception("no brokers")
        ), patch("services.service_speak.app.time.sleep", side_effect=fake_sleep), patch(
            "services.service_speak.app.touch_heartbeat"
        ) as mock_heartbeat, patch(
            "services.service_speak.app.send_event"
        ):
            with pytest.raises(RuntimeError, match="stop-test-loop"):
                consume_speak()

        assert sleep_calls == [
            KAFKA_CONSUMER_RETRY_INITIAL_SECONDS,
            KAFKA_CONSUMER_RETRY_INITIAL_SECONDS * 2,
            KAFKA_CONSUMER_RETRY_INITIAL_SECONDS * 4,
        ]
        # Touched once per attempt before each connect, in addition to the 3 sleeps.
        assert mock_heartbeat.call_count == 3


def test_intent_is_passed_to_prompt_builder():
    """A routine's `intent` in the speak payload reaches build_llm_system_prompt."""
    from common import jsonutil

    message = MagicMock()
    message.value = jsonutil.dumps(
        {"text": "Good night, everyone.", "bypass_sleeping_gate": True, "intent": "goodnight"}
    )
    with patch("services.service_speak.app.get_mute_state", lambda: (False, False)), patch(
        "services.service_speak.app.track_speak_text"
    ), patch(
        "services.service_speak.app.get_blended_personality",
        lambda: {"name": "t", "mood": "neutral", "blended": {}},
    ), patch(
        "services.service_speak.app.get_claude_config", lambda: {"api_key": "x"}
    ), patch(
        "services.service_speak.app.build_llm_system_prompt", return_value="sys"
    ) as mock_build, patch(
        "services.service_speak.app.call_claude_haiku", return_value=None
    ), patch(
        "services.service_speak.app.generate_tts", return_value="t.mp3"
    ), patch(
        "services.service_speak.app.send_event"
    ):
        process_speak_message(message)
    mock_build.assert_called_once()
    assert mock_build.call_args.kwargs["intent"] == "goodnight"
