"""Vital signs of the machine Alfr3d runs on: CPU, memory, disks, network, temperature.

Read from /proc and /sys, which inside a container still describe the whole host for everything
here except the network. A container has its own network namespace, so the host's interface
counters come from a read-only bind mount (docker-compose.yml: /proc/1/net -> /host/net). Mount
the folder, not net/dev alone: Linux 6.8.0-163 refuses the single file, and then the container
can't start. Without the mount the network reading is reported as missing, never as the
container's own traffic.

Pending updates, reboot state and backups can't be seen from in here at all: they arrive in the
snapshot setup/host_usage.sh writes from the host's crontab.

Every reader returns None (or an empty list) for a value it can't get. Nothing is estimated.
"""

import glob
import os
import re
import shutil
import threading
import time
from collections import deque

PROC = os.environ.get("HOST_PROC", "/proc")
SYS = os.environ.get("HOST_SYS", "/sys")
NET_DEV = os.environ.get("HOST_NET_DEV", "/host/net/dev")
SNAPSHOT = os.environ.get("HOST_USAGE_FILE", "/project/host_usage/host_usage.tsv")
# The repo checkout and the container's own root (Docker's data folder) are both on host
# filesystems. Usually it is the same one, and then it is reported once.
DISK_PATHS = (("Main disk", "/"), ("Alfr3d folder", "/project"))

SAMPLE_SECONDS = 10
HISTORY_SAMPLES = 180  # half an hour
SECTOR = 512  # /proc/diskstats counts 512-byte sectors whatever the drive's real sector size

_WHOLE_DISK = re.compile(r"^(sd[a-z]+|vd[a-z]+|nvme\d+n\d+|mmcblk\d+)$")
# Bridges, container links and tunnels repeat traffic that already crossed a real interface.
_VIRTUAL_NIC = re.compile(r"^(lo|docker|br-|veth|virbr|ifb|tun|tap|tailscale|wg|dummy)")
# hwmon drivers that report the processor, best first.
_CPU_SENSORS = ("coretemp", "k10temp", "zenpower", "cpu_thermal")


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _read_int(path):
    try:
        return int(_read(path))
    except (TypeError, ValueError):
        return None


def read_cpu_times():
    """{"cpu": (busy, iowait, total), "cpu0": ...} in clock ticks since boot."""
    times = {}
    for line in (_read(f"{PROC}/stat") or "").splitlines():
        if not line.startswith("cpu"):
            continue
        name, *values = line.split()
        # user nice system idle iowait irq softirq steal; guest time is already inside user
        ticks = [int(v) for v in values[:8]] + [0] * (8 - len(values[:8]))
        total = sum(ticks)
        times[name] = (total - ticks[3] - ticks[4], ticks[4], total)
    return times


def read_memory():
    fields = {}
    for line in (_read(f"{PROC}/meminfo") or "").splitlines():
        key, _, rest = line.partition(":")
        value = rest.split()
        if value and value[0].isdigit():
            fields[key] = int(value[0]) * 1024
    if not fields.get("MemTotal") or "MemAvailable" not in fields:
        return None
    swap_total = fields.get("SwapTotal", 0)
    return {
        "total": fields["MemTotal"],
        # "Available", not "free": Linux lends idle memory to the file cache and takes it back.
        "available": fields["MemAvailable"],
        "used": fields["MemTotal"] - fields["MemAvailable"],
        "swap_total": swap_total,
        "swap_used": swap_total - fields.get("SwapFree", 0),
    }


def read_disk_counters():
    """{device: (bytes_read, bytes_written, ms_busy)} for whole physical disks."""
    counters = {}
    for line in (_read(f"{PROC}/diskstats") or "").splitlines():
        p = line.split()
        if len(p) >= 13 and _WHOLE_DISK.match(p[2]):
            counters[p[2]] = (int(p[5]) * SECTOR, int(p[9]) * SECTOR, int(p[12]))
    return counters


def read_net_counters():
    """(bytes_in, bytes_out) summed over the host's real interfaces, or None if not mounted."""
    text = _read(NET_DEV)
    if text is None:
        return None
    rx = tx = 0
    for line in text.splitlines():
        name, sep, rest = line.partition(":")
        fields = rest.split()
        if not sep or len(fields) < 9 or _VIRTUAL_NIC.match(name.strip()):
            continue
        rx += int(fields[0])
        tx += int(fields[8])
    return rx, tx


def read_temperature():
    """Processor temperature in Celsius, or None on hardware that doesn't report one."""
    found = {}
    for folder in glob.glob(f"{SYS}/class/hwmon/hwmon*"):
        driver = (_read(f"{folder}/name") or "").strip()
        if driver in _CPU_SENSORS:
            readings = [_read_int(f) for f in glob.glob(f"{folder}/temp*_input")]
            readings = [r for r in readings if r]
            if readings:
                found[driver] = max(readings) / 1000
    for driver in _CPU_SENSORS:
        if driver in found:
            return round(found[driver], 1)
    for zone in glob.glob(f"{SYS}/class/thermal/thermal_zone*"):
        if (_read(f"{zone}/type") or "").strip() == "x86_pkg_temp":
            value = _read_int(f"{zone}/temp")
            return round(value / 1000, 1) if value else None
    return None


def read_filesystems():
    """Capacity of each distinct host filesystem in DISK_PATHS."""
    seen, disks = set(), []
    for label, path in DISK_PATHS:
        try:
            usage = shutil.disk_usage(path)
        except OSError:
            continue
        # The container's root is an overlay with its own device id, so match on size instead.
        if usage.total in seen or not usage.total:
            continue
        seen.add(usage.total)
        disks.append(
            # "Free" is what a normal process may still write, so root's reserve counts as used.
            {
                "label": label,
                "total": usage.total,
                "free": usage.free,
                "used": usage.total - usage.free,
            }
        )
    return disks


def read_identity():
    """Facts that only change with a reboot or new hardware."""
    dmi = f"{SYS}/class/dmi/id"
    parts = [(_read(f"{dmi}/{f}") or "").strip() for f in ("sys_vendor", "product_name")]
    # Unbranded boards ship these placeholders; they say nothing about the machine.
    junk = ("", "default string", "to be filled by o.e.m.", "system product name")
    model = " ".join(p for p in parts if p.lower() not in junk)
    cpu = re.search(r"^model name\s*:\s*(.+)$", _read(f"{PROC}/cpuinfo") or "", re.M)
    drives = []
    for path in sorted(glob.glob(f"{SYS}/block/*")):
        name = os.path.basename(path)
        sectors = _read_int(f"{path}/size")
        if _WHOLE_DISK.match(name) and sectors:
            drives.append(
                {
                    "device": name,
                    "model": (_read(f"{path}/device/model") or "").strip() or None,
                    "size": sectors * SECTOR,
                }
            )
    return {
        "model": model or None,
        "kernel": os.uname().release,
        "cpu_model": cpu.group(1).strip() if cpu else None,
        "drives": drives,
    }


def read_snapshot(path=None):
    """The host crontab's findings (setup/host_usage.sh), or None when it has never run.

    Age is returned rather than judged here, so a stale snapshot can be shown as stale."""
    text = _read(path or SNAPSHOT)
    if text is None:
        return None
    snap = {"taken_at": None, "updates": None, "reboot_required": None, "backup": None}
    for line in text.splitlines():
        cols = line.split("\t")
        try:
            if cols[0] == "ts":
                snap["taken_at"] = int(cols[1])
            elif cols[0] == "updates":
                lists_at = int(cols[3])
                snap["updates"] = {
                    "total": int(cols[1]),
                    "security": int(cols[2]),
                    "lists_at": lists_at or None,
                }
            elif cols[0] == "reboot":
                snap["reboot_required"] = cols[1] == "1"
                snap["kernel_installed"] = cols[2] or None
            elif cols[0] == "backup_newest" and int(cols[1]) > 0:
                snap["backup"] = {"newest_at": int(cols[1]), "count": int(cols[2])}
        except (IndexError, ValueError):
            continue
    return snap if snap["taken_at"] else None


def _percent(part, whole):
    return round(100.0 * part / whole, 1) if whole > 0 else None


class HostSampler:
    """Turns ever-growing kernel counters into rates by comparing consecutive samples, and keeps
    the last half hour in memory. Nothing is written to disk; a restart starts a new history."""

    def __init__(self):
        self._lock = threading.Lock()
        self._previous = None
        self._current = None
        self.history = deque(maxlen=HISTORY_SAMPLES)

    def sample(self, now=None, clock=None):
        """Take one sample. `now` is wall time for the history, `clock` is monotonic for rates."""
        now = time.time() if now is None else now
        raw = {
            "clock": time.monotonic() if clock is None else clock,
            "cpu": read_cpu_times(),
            "disk": read_disk_counters(),
            "net": read_net_counters(),
        }
        with self._lock:
            before, self._previous = self._previous, raw
            reading = self._rates(before, raw) if before else self._rates(raw, raw)
            reading["memory"] = read_memory()
            reading["temperature"] = read_temperature()
            self._current = reading
            memory = reading["memory"]
            self.history.append(
                {
                    "t": round(now),
                    "cpu": reading["cpu_percent"],
                    "memory": _percent(memory["used"], memory["total"]) if memory else None,
                    "read": reading["disk_read"],
                    "write": reading["disk_write"],
                    "rx": reading["net_rx"],
                    "tx": reading["net_tx"],
                    "temperature": reading["temperature"],
                }
            )
            return reading

    @staticmethod
    def _rates(before, after):
        seconds = after["clock"] - before["clock"]

        def cpu(name, field=0):
            a, b = before["cpu"].get(name), after["cpu"].get(name)
            return _percent(b[field] - a[field], b[2] - a[2]) if a and b else None

        def rate(delta):
            # A counter that went backwards means a drive or interface was replaced mid-sample.
            return round(delta / seconds) if seconds > 0 and delta >= 0 else None

        drives = {}
        for name, b in after["disk"].items():
            a = before["disk"].get(name)
            if a and seconds > 0:
                drives[name] = {
                    "read": rate(b[0] - a[0]),
                    "write": rate(b[1] - a[1]),
                    "busy": min(100.0, _percent(max(0, b[2] - a[2]), seconds * 1000)),
                }

        def total(field):
            values = [d[field] for d in drives.values() if d[field] is not None]
            return sum(values) if values else None

        cores = sorted((n for n in after["cpu"] if n != "cpu"), key=lambda n: int(n[3:]))
        net = before["net"] and after["net"]
        return {
            "cpu_percent": cpu("cpu"),
            "cpu_iowait": cpu("cpu", 1),
            "cpu_cores": [cpu(n) for n in cores],
            "disk_read": total("read"),
            "disk_write": total("write"),
            "disk_busy": max((d["busy"] for d in drives.values()), default=None),
            "drives": drives,
            "net_rx": rate(after["net"][0] - before["net"][0]) if net else None,
            "net_tx": rate(after["net"][1] - before["net"][1]) if net else None,
        }

    def snapshot(self):
        """(latest reading or None, history oldest first)."""
        with self._lock:
            return self._current, list(self.history)


def read_uptime():
    text = _read(f"{PROC}/uptime")
    return float(text.split()[0]) if text else None


def read_load():
    text = _read(f"{PROC}/loadavg")
    return [float(v) for v in text.split()[:3]] if text else None


sampler = HostSampler()
