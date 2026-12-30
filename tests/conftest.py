"""Pytest configuration and fixtures for ALFR3D services testing.

Fixtures that need external infrastructure (MySQL, Kafka) are driven by
environment variables and automatically ``pytest.skip`` when the infrastructure
is not reachable, so the unit test suite runs anywhere. Integration tests run
when the infra is available (e.g. in CI, where MySQL and Kafka are started via
GitHub Actions services or the ``tests/docker-compose.yml`` stack).
"""

import os
import sys
import time
import pytest
import pymysql
from kafka import KafkaConsumer
from dotenv import load_dotenv

load_dotenv()


def is_mysql_responsive(config, timeout=5):
    try:
        conn = pymysql.connect(**config, connect_timeout=timeout)
        conn.close()
        return True
    except Exception:
        return False


def wait_for_kafka_message(kafka_bootstrap_servers, topic, expected_value, timeout=30):
    """Helper function to wait for a Kafka message containing expected_value."""
    import uuid

    consumer = KafkaConsumer(
        topic,
        bootstrap_servers=kafka_bootstrap_servers,
        group_id=f"test-group-{uuid.uuid4()}",
        auto_offset_reset="earliest",
        consumer_timeout_ms=1000,
    )
    start_time = time.time()
    while time.time() - start_time < timeout:
        records = consumer.poll(timeout_ms=1000)
        if not records:
            continue
        for partition_records in records.values():
            for record in partition_records:
                message_value = record.value.decode("utf-8")
                if expected_value in message_value:
                    consumer.close()
                    return True
    consumer.close()
    return False


def wait_for_db_user(mysql_config, username, exists=True, timeout=30):
    """Helper function to wait for a user to exist or not exist in DB."""
    start_time = time.time()
    while time.time() - start_time < timeout:
        conn = pymysql.connect(**mysql_config)
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM user WHERE username = %s", (username,))
        user = cursor.fetchone()
        cursor.close()
        conn.close()
        if exists and user is not None:
            return True
        if not exists and user is None:
            return True
        time.sleep(0.5)
    return False


def _mysql_config_from_env():
    return {
        "host": os.getenv("MYSQL_TEST_HOST", "localhost"),
        "port": int(os.getenv("MYSQL_TEST_PORT", "3306")),
        "user": os.getenv("MYSQL_TEST_USER", "root"),
        "password": os.getenv("MYSQL_TEST_PASSWORD", "testrootpassword"),
        "database": os.getenv("MYSQL_TEST_DB", "test_alfr3d_db"),
    }


@pytest.fixture(autouse=True)
def _no_device_command_db_writes(monkeypatch):
    """Every device control call now records itself in device_command_history via
    common.device_commands._insert(). Unit tests must never open a real DB connection for it
    (on the NUC, the pool's default localhost:3306 is production), so the write is captured in
    a list instead. `common` is imported both as `common` and `services.common`, so both module
    objects are patched. Tests that check the recorded row read `captured`."""
    import importlib

    captured = []
    for name in ("common.device_commands", "services.common.device_commands"):
        try:
            module = importlib.import_module(name)
        except Exception:  # noqa: BLE001 -- not importable from this test's path
            continue
        monkeypatch.setattr(module, "_insert", lambda sql, args: captured.append((sql, args)))
    return captured


@pytest.fixture(scope="session")
def kafka_bootstrap_servers():
    """Kafka bootstrap servers for integration tests, skipping if unavailable."""
    servers = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
    try:
        consumer = KafkaConsumer(
            "test-reachability",
            bootstrap_servers=servers,
            auto_offset_reset="earliest",
            consumer_timeout_ms=1000,
        )
        consumer.poll(timeout_ms=3000)
        consumer.close()
    except Exception as exc:
        pytest.skip(f"Kafka unavailable at {servers}: {exc}")
    return servers


@pytest.fixture(scope="session")
def mysql_config():
    """MySQL connection settings for integration tests, skipping if unavailable."""
    config = _mysql_config_from_env()
    if not is_mysql_responsive(config):
        pytest.skip(f"MySQL test database unavailable at {config['host']}:{config['port']}")
    return config


@pytest.fixture(scope="session")
def frontend_app():
    """FastAPI app fixture for frontend tests."""
    from services.service_frontend.app import app

    return app


@pytest.fixture(scope="session")
def frontend_client(frontend_app):
    """FastAPI TestClient for frontend tests."""
    from auth import jwt_utils
    from fastapi.testclient import TestClient

    token = jwt_utils.create_access_token(1, "owner")
    return TestClient(frontend_app, headers={"Authorization": f"Bearer {token}"})


@pytest.fixture(scope="session")
def apply_database_schema(mysql_config):
    """Apply database schema and seed data for tests."""
    sys.path.insert(
        0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "setup", "migrations")
    )
    from run_sql import split_sql_script

    conn = pymysql.connect(**mysql_config)
    cursor = conn.cursor()

    # Reset any schema left over from a previous run so the fixture is idempotent.
    cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
    for table in (
        "integrations_tokens",
        "calendar_events",
        "quips",
        "config",
        "environment",
        "routines",
        "device_history",
        "device",
        "states",
        "device_types",
        "user_types",
        "user",
        "smarthome_devices",
        "device_command_history",
        "environment_history",
        "personality",
        "context",
        "listening_history",
        "speaker_groups",
        "refresh_tokens",
        "alembic_version",
    ):
        cursor.execute(f"DROP TABLE IF EXISTS `{table}`")
    cursor.execute("SET FOREIGN_KEY_CHECKS = 1")
    for event in (
        "cleanup_device_history_event",
        "cleanup_calendar_events_event",
        "cleanup_device_command_history_event",
    ):
        cursor.execute(f"DROP EVENT IF EXISTS `{event}`")
    cursor.execute("DROP TRIGGER IF EXISTS `before_device_update`")

    with open("setup/createTables.sql", "r") as f:
        sql = f.read()
    statements = split_sql_script(sql)
    for stmt in statements:
        if stmt:
            cursor.execute(stmt)

    conn.commit()
    cursor.close()
    conn.close()
    return True
