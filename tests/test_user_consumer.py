"""How service_user reads its Kafka topic: once, in order, and never the whole history again."""

import importlib
import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import common
from kafka.errors import KafkaError

# service_user connects to Kafka and reads its DB env at import time; stub both.
for _name in (
    "MYSQL_DATABASE",
    "MYSQL_USER",
    "MYSQL_PSWD",
    "MYSQL_NAME",
    "ALFR3D_ENV_NAME",
):
    os.environ.setdefault(_name, "test")
with patch.object(common, "get_producer", return_value=MagicMock()), patch.object(
    common, "get_kafka_url", return_value="kafka:9092"
):
    user_app = importlib.import_module("services.service_user.app")


def _message(value, key=None):
    return SimpleNamespace(value=value, key=key)


def _consumer(*messages):
    consumer = MagicMock()
    consumer.poll.return_value = {"user-0": list(messages)} if messages else {}
    return consumer


def test_kafka_keeps_the_position_and_a_new_group_skips_the_history():
    with patch.object(user_app, "KafkaConsumer") as consumer:
        user_app.connect_consumer()
    kwargs = consumer.call_args.kwargs
    assert kwargs["group_id"] == "user-service"
    assert kwargs["auto_offset_reset"] == "latest"
    assert kwargs["enable_auto_commit"] is False


def test_a_backlog_of_refreshes_is_one_refresh_after_the_changes():
    calls = []
    refresh = _message(b"refresh-all")
    with patch.object(user_app, "refresh_all", lambda: calls.append("refresh")), patch.object(
        user_app.User, "create", lambda self: calls.append(f"create {self.name}")
    ), patch.object(user_app.User, "delete", lambda self: calls.append(f"delete {self.name}")):
        user_app.handle_messages(
            [refresh, _message(b"sample", b"create"), refresh, _message(b"sample", b"delete")]
        )
    assert calls == ["create sample", "delete sample", "refresh"]


def test_the_position_is_saved_only_after_the_work():
    consumer = _consumer(_message(b"refresh-all"))
    with patch.object(user_app, "refresh_all") as refresh:
        refresh.side_effect = lambda: consumer.commit.assert_not_called()
        assert user_app.run_once(consumer) is True
    refresh.assert_called_once()
    consumer.commit.assert_called_once()


def test_exit_is_saved_too_so_a_restart_does_not_exit_again():
    consumer = _consumer(_message(b"alfr3d-user.exit"))
    assert user_app.run_once(consumer) is False
    consumer.commit.assert_called_once()


def test_an_empty_poll_and_a_failed_save_do_not_stop_the_service():
    assert user_app.run_once(_consumer()) is True
    consumer = _consumer(_message(None), _message(b"\xff"))
    consumer.commit.side_effect = KafkaError("rebalanced")
    assert user_app.run_once(consumer) is True
