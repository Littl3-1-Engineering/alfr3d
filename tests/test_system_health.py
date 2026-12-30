"""The health map: host readings, what counts as a problem, and who may see it."""

import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "service_api"))
os.environ.setdefault("MYSQL_DATABASE", "localhost")
os.environ.setdefault("MYSQL_USER", "root")
os.environ.setdefault("MYSQL_PSWD", "testrootpassword")
os.environ.setdefault("MYSQL_NAME", "test_alfr3d_db")
os.environ.setdefault("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
os.environ.setdefault("ALFR3D_ENV_NAME", "test")
os.environ.setdefault(
    "ALFR3D_SECRETS_KEY",
    "8pS1sOe6r8kM2v3z1Q5X0jz3n5aQ6l1V9j0k3m0zQeM=",  # pragma: allowlist secret
)

import host_metrics as hm  # noqa: E402
from auth import jwt_utils  # noqa: E402
from routes import containers, system_health as sh  # noqa: E402

GIB = 1024**3
NOW = 1_800_000_000


@pytest.fixture()
def host(tmp_path, monkeypatch):
    """A fake /proc, /sys and network mount whose counters a test can move forward."""
    proc, sys_dir, net = tmp_path / "proc", tmp_path / "sys", tmp_path / "net_dev"
    proc.mkdir()
    (sys_dir / "class/hwmon/hwmon0").mkdir(parents=True)
    monkeypatch.setattr(hm, "PROC", str(proc))
    monkeypatch.setattr(hm, "SYS", str(sys_dir))
    monkeypatch.setattr(hm, "NET_DEV", str(net))

    def write(busy=0, idle=0, iowait=0, read=0, written=0, ms=0, rx=0, tx=0):
        cpu = f"{busy} 0 0 {idle} {iowait} 0 0 0 0 0"
        (proc / "stat").write_text(f"cpu  {cpu}\ncpu0 {cpu}\nintr 5\n")
        (proc / "meminfo").write_text(
            "MemTotal: 16000 kB\nMemFree: 100 kB\nMemAvailable: 12000 kB\n"
            "SwapTotal: 0 kB\nSwapFree: 0 kB\n"
        )
        (proc / "diskstats").write_text(
            f" 259 0 nvme0n1 1 0 {read} 0 1 0 {written} 0 0 {ms} 0\n"
            f" 259 1 nvme0n1p1 1 0 {read} 0 1 0 {written} 0 0 {ms} 0\n"
        )
        line = "{}: {} 0 0 0 0 0 0 0 {} 0 0 0 0 0 0 0\n"
        net.write_text(
            "Inter-| Receive\n face |bytes\n"
            + line.format("enp1s0", rx, tx)
            + line.format("docker0", 10**9, 10**9)
            + line.format("vethab12", 10**9, 10**9)
        )

    write()
    return write, sys_dir, net


def test_rates_come_from_two_samples(host):
    write, *_ = host
    sampler = hm.HostSampler()
    first = sampler.sample(now=0, clock=0)
    assert first["cpu_percent"] is None and first["disk_read"] is None  # nothing to compare yet

    write(busy=250, idle=700, iowait=50, read=2000, written=4000, ms=5000, rx=10_000, tx=5_000)
    got = sampler.sample(now=10, clock=10)
    assert got["cpu_percent"] == 25.0  # waiting on the disk is not the processor being busy
    assert got["cpu_iowait"] == 5.0
    assert got["cpu_cores"] == [25.0]
    # The partition row repeats its disk's traffic and must not be added to it.
    assert got["disk_read"] == 2000 * 512 / 10 and got["disk_write"] == 4000 * 512 / 10
    assert got["disk_busy"] == 50.0
    assert (got["net_rx"], got["net_tx"]) == (1000, 500)  # docker0 and veth are not counted


def test_counter_reset_is_not_a_negative_rate(host):
    write, *_ = host
    write(rx=10_000)
    sampler = hm.HostSampler()
    sampler.sample(now=0, clock=0)
    write(rx=5)
    assert sampler.sample(now=10, clock=10)["net_rx"] is None


def test_missing_network_mount_reads_as_unknown(host):
    _write, _sys, net = host
    net.unlink()
    sampler = hm.HostSampler()
    sampler.sample(now=0, clock=0)
    assert sampler.sample(now=10, clock=10)["net_rx"] is None


def test_temperature_prefers_the_processor(host):
    _write, sys_dir, _net = host
    assert hm.read_temperature() is None
    for i, (driver, value) in enumerate([("nvme", 70000), ("coretemp", 51000)]):
        folder = sys_dir / f"class/hwmon/hwmon{i}"
        folder.mkdir(exist_ok=True)
        (folder / "name").write_text(driver + "\n")
        (folder / "temp1_input").write_text(f"{value}\n")
    assert hm.read_temperature() == 51.0


def test_snapshot(tmp_path):
    f = tmp_path / "host_usage.tsv"
    assert hm.read_snapshot(str(f)) is None
    f.write_text(
        "ts\t1000\ndocker\tImages\t3GB\t1GB\nbackup_newest\t900\t7\n"
        "updates\t12\t3\t800\nreboot\t1\t6.8.0-52-generic\n"
    )
    got = hm.read_snapshot(str(f))
    assert got["updates"] == {"total": 12, "security": 3, "lists_at": 800}
    assert got["reboot_required"] is True and got["kernel_installed"] == "6.8.0-52-generic"
    assert got["backup"] == {"newest_at": 900, "count": 7}
    # A file from before this feature has no update lines: unknown, not "up to date".
    f.write_text("ts\t1000\nbackup_newest\t0\t0\n")
    old = hm.read_snapshot(str(f))
    assert old["updates"] is None and old["reboot_required"] is None and old["backup"] is None


def test_snapshot_lines_are_written_by_the_host_script_and_ignored_by_the_disk_card():
    script = (ROOT / "setup/host_usage.sh").read_text()
    assert "printf 'updates\\t" in script and "printf 'reboot\\t" in script


def test_thresholds_match_the_cards():
    """service_api can't import service_sa, so the numbers are repeated and pinned here."""
    source = (ROOT / "services/service_sa/sa/disk.py").read_text()
    scope = {}
    pattern = r"^(?:WARN_FREE|CRIT_FREE|BACKUP_WARN|BACKUP_CRIT).*$"
    for line in re.findall(pattern, source, re.M):
        exec(line, {"WARN_DAYS_LEFT": 0}, scope)  # plain constant assignments
    for name in (
        "WARN_FREE_FRACTION",
        "WARN_FREE_BYTES",
        "CRIT_FREE_FRACTION",
        "CRIT_FREE_BYTES",
        "BACKUP_WARN_SECONDS",
        "BACKUP_CRITICAL_SECONDS",
    ):
        assert getattr(sh, name) == scope[name], name


# --- containers ---


def test_docker_sizes():
    assert containers._parse_size("1.5GiB") == int(1.5 * GIB)
    assert containers._parse_size("3.2MB") == 3_200_000
    assert containers._parse_size("12kB") == 12_000
    assert containers._parse_size("0B") == 0
    assert containers._parse_size("--") is None


def test_details_are_collected_but_not_broadcast(monkeypatch):
    inspect = (
        "alfr3d-service-user-1,running,healthy,2,,0,2027-01-01T00:00:00.5Z,alfr3d-service-user,"
        "unless-stopped,service-user,kafka:service_healthy:false,mysql:service_started:false"
    )
    replies = {
        "ps": '{"Names": "alfr3d-service-user-1"}',
        "stats": "alfr3d-service-user-1,8.0%,1.0%,160MiB / 16GiB,3MB / 1MB,0B / 20kB",
        "info": "4",
        "inspect": inspect,
    }
    monkeypatch.setattr(containers, "is_docker_available", lambda: True)
    monkeypatch.setattr(containers, "run_docker_command", lambda cmd, env: replies[cmd[1]])
    monkeypatch.setattr(containers, "_ncpu_cache", {"value": None})
    monkeypatch.setattr(containers, "_latest", {"at": 0.0, "containers": None})

    (public,) = containers.fetch_container_metrics()
    assert set(public) == set(containers._PUBLIC_KEYS)

    (detail,), _age = containers.latest_container_details()
    assert detail["cpu"] == 2.0 and detail["mem_bytes"] == 160 * 1024**2
    assert detail["net_rx_bytes"] == 3_000_000 and detail["disk_write_bytes"] == 20_000
    assert detail["depends_on"] == ["kafka", "mysql"] and detail["service"] == "service-user"


def test_no_mock_containers_when_docker_is_away(monkeypatch):
    monkeypatch.setattr(containers, "is_docker_available", lambda: False)
    monkeypatch.setattr(containers, "_latest", {"at": 0.0, "containers": None})
    assert containers.fetch_container_metrics()  # the old panel still gets its placeholder
    assert containers.latest_container_details() == (None, None)
    assert sh.container_findings(sh.describe_containers(None, NOW))[0]["severity"] == "warn"


def container(**over):
    base = {
        "name": "alfr3d-kafka-1",
        "service": "kafka",
        "state": "running",
        "health": "healthy",
        "restarts": 0,
        "exit_code": 0,
        "restart_policy": "unless-stopped",
        "started_at": None,
        "cpu": 1.0,
        "mem": 1.0,
        "idle": False,
        "ondemand": False,
    }
    return {**base, **over}


@pytest.mark.parametrize(
    "over, status",
    [
        ({}, "ok"),
        ({"health": "none"}, "ok"),
        ({"cpu": 99.0, "mem": 99.0}, "ok"),  # busy is not broken
        ({"health": "unhealthy"}, "down"),
        ({"health": "starting"}, "starting"),
        ({"state": "restarting"}, "down"),
        ({"state": "exited"}, "down"),
        ({"state": "exited", "restart_policy": "no"}, "idle"),
        ({"state": "exited", "restart_policy": "no", "exit_code": 1}, "down"),
        ({"state": "paused"}, "warn"),
    ],
)
def test_container_status(over, status):
    assert sh.container_status(container(**over)) == status


def test_restart_loop_needs_a_recent_restart():
    def findings(started):
        c = container(restarts=5, started_at=started)
        return sh.container_findings(sh.describe_containers([c], NOW))

    assert findings(sh._iso(NOW - 600).replace("+00:00", "Z"))[0]["severity"] == "warn"
    assert findings(sh._iso(NOW - 90_000).replace("+00:00", "Z")) == []  # old news


# --- host findings ---


def healthy_host(**over):
    base = {
        "disks": [{"label": "Main disk", "total": 500 * GIB, "free": 300 * GIB}],
        "memory": {"total": 16 * GIB, "available": 9 * GIB},
        "temperature": 50.0,
        "updates": {"stale": False, "security": 0, "total": 0, "reboot_required": False},
        "backup": {"newest_epoch": NOW - 3600},
        "certs": {"status": "ok", "certs": []},
        "learners": {"status": "ok", "stale": []},
    }
    return {**base, **over}


def test_healthy_host_has_nothing_to_say():
    assert sh.host_findings(healthy_host(), [], NOW) == []
    # Unknown is not a fault either.
    unknown = healthy_host(memory=None, temperature=None, backup=None, certs=None, learners=None)
    assert sh.host_findings(unknown, [], NOW) == []


@pytest.mark.parametrize(
    "over, node, severity",
    [
        (
            {"disks": [{"label": "D", "total": 500 * GIB, "free": 90 * GIB}]},
            "host.disk",
            "warn",
        ),
        (
            {"disks": [{"label": "D", "total": 500 * GIB, "free": 40 * GIB}]},
            "host.disk",
            "critical",
        ),
        ({"memory": {"total": 16 * GIB, "available": 1 * GIB}}, "host.memory", "warn"),
        ({"temperature": 96.0}, "host.cpu", "critical"),
        ({"backup": {"newest_epoch": NOW - 40 * 3600}}, "host.upkeep", "warn"),
        ({"backup": {"newest_epoch": NOW - 100 * 3600}}, "host.upkeep", "critical"),
        (
            {"certs": {"status": "expiring", "certs": [{"name": "x", "days_left": 3}]}},
            "host.upkeep",
            "warn",
        ),
    ],
)
def test_host_findings(over, node, severity):
    (finding,) = sh.host_findings(healthy_host(**over), [], NOW)
    assert (finding["node"], finding["severity"]) == (node, severity)


def test_stale_snapshot_silences_its_own_old_numbers():
    updates = {"stale": True, "security": 4, "total": 9, "reboot_required": True}
    (finding,) = sh.host_findings(healthy_host(updates=updates), [], NOW)
    assert "stopped" in finding["title"]


def test_a_short_cpu_burst_is_ignored():
    hot = [{"cpu": 99.0}] * sh.CPU_WARN_SAMPLES
    assert sh.host_findings(healthy_host(), hot, NOW)[0]["node"] == "host.cpu"
    assert sh.host_findings(healthy_host(), [{"cpu": 20.0}] + hot[1:], NOW) == []
    assert sh.host_findings(healthy_host(), hot[1:], NOW) == []


# --- outside ---


def cloud_node(id, status="ok", latency=20):
    message = "It broke."
    return {
        "id": id,
        "name": id.title(),
        "status": status,
        "message": message,
        "latency_ms": latency,
    }


def test_offline_is_one_finding_not_seven():
    down = [cloud_node(i, "error", None) for i in ("google", "spotify")]
    off = cloud_node("claude", "off", None)
    (finding,) = sh.outside_findings(down + [off], [])
    assert finding["node"] == "cloud" and finding["severity"] == "critical"
    (one,) = sh.outside_findings([cloud_node("google", "error"), cloud_node("spotify")], [])
    assert one["node"] == "cloud.google" and one["severity"] == "warn"


def test_services_not_set_up_are_never_contacted(monkeypatch):
    monkeypatch.setattr(sh, "_reach", lambda host: pytest.fail("contacted " + host))
    spec = {"id": "x", "name": "X", "host": "example.invalid", "check": lambda: ("off", "No")}
    assert sh._cloud_node(spec)["status"] == "off"


def test_a_failed_check_is_unknown_not_broken(monkeypatch):
    monkeypatch.setattr(sh, "_reach", lambda host: 12)

    def boom():
        raise RuntimeError("db gone")

    node = sh._cloud_node({"id": "x", "name": "X", "host": "h", "check": boom})
    assert node["status"] == "unknown" and sh.outside_findings([node], []) == []


def entity(id, name, kind, online=True, ha=None, source="homeassistant", esp=None):
    return {
        "id": id,
        "name": name,
        "source": source,
        "kind": kind,
        "room": "Kitchen",
        "online": online,
        "ha_device_id": ha,
        "esp_entity_id": esp,
    }


def test_entities_collapse_into_devices():
    devices = sh.group_entities(
        [
            entity(1, "Kettle power", "sensor", online=False, ha="k"),
            entity(2, "Kettle", "switch", ha="k"),
            entity(3, "Lamp", "light", online=False),
            entity(4, "Air temperature", "sensor", source="esphome", esp="air:1"),
            entity(5, "Air humidity", "sensor", source="esphome", esp="air:2"),
        ]
    )
    assert len(devices) == 3
    kettle = next(d for d in devices if d["name"] == "Kettle")
    assert kettle["kind"] == "switch" and kettle["online"] is True


def device(name, kind="light", via="homeassistant", online=True):
    return {"id": name, "name": name, "kind": kind, "room": None, "via": via, "online": online}


def test_devices_behind_a_dead_hub_are_unknown():
    home = sh.build_home([device("Lamp")], ("error", "No answer."), [])
    assert home[0]["devices"][0]["status"] == "unknown" and home[0]["online"] == 0
    (finding,) = sh.outside_findings([], home)
    assert finding["node"] == "home.homeassistant" and finding["severity"] == "warn"


def test_smartthings_devices_follow_their_cloud():
    cloud = [cloud_node("smartthings", "error"), cloud_node("github")]
    home = sh.build_home([device("Plug", via="smartthings")], ("off", ""), cloud)
    assert [h["id"] for h in home] == ["smartthings"]
    assert home[0]["devices"][0]["status"] == "unknown"
    assert len(sh.outside_findings(cloud, home)) == 1  # one cause, reported once


def test_offline_lamp_informs_offline_camera_warns():
    home = sh.build_home(
        [
            device("Lamp", online=False),
            device("Porch", kind="camera", online=False),
            device("Printer", via="network", online=False),
        ],
        ("ok", ""),
        [],
    )
    got = {f["title"]: f["severity"] for f in sh.outside_findings([], home)}
    assert got == {
        "Camera offline: Porch": "warn",
        "1 Home Assistant device not responding": "info",
    }


def test_outside_cache_never_blocks_and_survives_errors():
    import threading
    import time

    gate, calls = threading.Event(), []

    def collect():
        calls.append(1)
        gate.wait(5)
        return {"n": len(calls)}

    cache = sh.OutsideCache(collect, ttl=60)
    assert cache.get() is None and cache.get() is None
    gate.set()
    for _ in range(100):
        if cache.get():
            break
        time.sleep(0.02)
    assert cache.get() == {"n": 1} and len(calls) == 1


# --- access ---


@pytest.fixture()
def client(monkeypatch):
    from fastapi.testclient import TestClient

    from app import app

    monkeypatch.setattr(sh, "_outside", sh.OutsideCache(lambda: None))
    return TestClient(app)


def _as(role):
    return {"Authorization": f"Bearer {jwt_utils.create_access_token(7, role, ttl_minutes=5)}"}


@pytest.mark.parametrize("role, code", [("owner", 200), ("technoking", 200)])
def test_owner_sees_the_map(client, role, code):
    response = client.get("/api/system/health-map", headers=_as(role))
    assert response.status_code == code
    body = response.json()
    assert body["cloud"] is None and body["host"]["kernel"]


@pytest.mark.parametrize("open_reads", ["", "true"])
def test_nobody_else_does(client, monkeypatch, open_reads):
    monkeypatch.setenv("ALFR3D_OPEN_READS", open_reads)
    assert client.get("/api/system/health-map").status_code == 401
    for role in ("guest", "resident", "alfr3d"):
        assert client.get("/api/system/health-map", headers=_as(role)).status_code == 403
