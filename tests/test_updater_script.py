"""Runs services/service_updater/run_update.sh for real: a small compose project, a git repository
standing in for GitHub, and a MySQL whose backup is read back. Needs Docker.

UPDATER_IMAGE=<image> runs the script inside that image, as an install does (CI builds it first).
Without it the script runs on this machine, which needs bash, git, jq and the docker CLI.
"""

import fcntl
import gzip
import json
import os
import shutil
import signal
import subprocess
import time
import uuid
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "services" / "service_updater" / "run_update.sh"
IMAGE = os.environ.get("UPDATER_IMAGE")


def _tools_present():
    if not all(shutil.which(tool) for tool in ("docker", "git", "jq")):
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


pytestmark = [
    pytest.mark.integration,
    pytest.mark.updater,
    pytest.mark.skipif(not _tools_present(), reason="needs Docker, git and jq"),
]

COMPOSE = """
services:
  mysql:
    image: mysql:8.0
    environment:
      MYSQL_ROOT_PASSWORD: rootpw  # pragma: allowlist secret
      MYSQL_DATABASE: home
      MYSQL_USER: app
      MYSQL_PASSWORD: apppw  # pragma: allowlist secret
    healthcheck:
      test: ["CMD-SHELL", "mysql -h127.0.0.1 -uapp -papppw home -e 'select 1'"]
      interval: 1s
      retries: 90
  migrate:
    profiles: ["test"]
    build: ./migrate
    depends_on:
      mysql:
        condition: service_healthy
  app:
    build: ./app
    init: true
    healthcheck:
      test: ["CMD", "test", "-f", "/healthy"]
      interval: 1s
      retries: 2
  once:
    image: alpine:3
    command: ["true"]
    restart: "no"
    labels:
      alfr3d.ondemand: "true"
"""
APP = "FROM alpine:3\nRUN echo {version} > /version{healthy}\nCMD sleep 100000\n"


def run(*cmd, cwd=None, check=True, **kwargs):
    return subprocess.run(
        cmd, cwd=cwd, check=check, capture_output=True, text=True, **kwargs
    ).stdout.strip()


class Install:
    def __init__(self, root: Path):
        self.project = f"updtest{uuid.uuid4().hex[:8]}"
        self.github = root / "github"
        self.repo = root / "install"
        self.status_dir = root / "status"
        self.backups = root / "backups"
        self.status_dir.mkdir()
        self.backups.mkdir()
        self.github.mkdir()
        self.git(self.github, "init", "-q", "-b", "main")
        self.release("v1.0.0")
        run("git", "clone", "-q", str(self.github), str(self.repo))
        self.compose("--profile", "test", "build")
        self.compose("up", "-d", "--wait", "mysql")
        self.compose("up", "-d")
        self.sql("CREATE TABLE t (note TEXT); INSERT INTO t VALUES ('keep me')")

    def git(self, repo, *args):
        return run("git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args, cwd=repo)

    def compose(self, *args, check=True):
        env = {**os.environ, "COMPOSE_PROJECT_NAME": self.project}
        return run("docker", "compose", *args, cwd=self.repo, check=check, env=env)

    def sql(self, statement):
        client = ("mysql", "-uroot", "-prootpw", "home", "-e", statement)
        return self.compose("exec", "-T", "mysql", *client)

    def release(self, tag, healthy=True, builds=True, migrates=True, files=None, orphan=False):
        """Publishes a release. `orphan` gives it a history that shares nothing with the install."""
        if orphan:
            self.git(self.github, "checkout", "-q", "--orphan", f"rewritten-{uuid.uuid4().hex[:6]}")
        app = APP.format(version=tag, healthy=" /healthy" if healthy else "")
        app = app.replace("/version /healthy", "/version && touch /healthy")
        contents = {
            "docker-compose.yml": COMPOSE,
            "app/Dockerfile": app if builds else "FROM alpine:3\nRUN exit 1\n",
            "migrate/Dockerfile": f"FROM alpine:3\nCMD {'true' if migrates else 'false'}\n",
            "app/notes.txt": tag,
            "services/service_updater/run_update.sh": SCRIPT.read_text(),
            **(files or {}),
        }
        for name, text in contents.items():
            path = self.github / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git(self.github, "add", "-A")
        self.git(self.github, "commit", "-q", "-m", tag)
        self.git(self.github, "tag", "-f", tag)

    def command(self, tag, **extra):
        env = {
            "TARGET_TAG": tag,
            "HOST_REPO_PATH": str(self.repo),
            "COMPOSE_PROJECT_NAME": self.project,
            "ALFR3D_REPO_URL": str(self.github),
            "RUN_ID": "run-1",
            "RETRY_DELAY_SECONDS": "1",
            "HEALTHCHECK_POLL_INTERVAL_SECONDS": "1",
            "HEALTHCHECK_TIMEOUT_SECONDS": "60",
            "UNHEALTHY_GRACE_SECONDS": "4",
            "MIN_FREE_MB": "100",
            **extra,
        }
        if not IMAGE:
            home = self.status_dir.parent / "home"  # the script writes to the global git config
            home.mkdir(exist_ok=True)
            env |= {"STATUS_DIR": str(self.status_dir), "BACKUP_DIR": str(self.backups)}
            return ["bash", str(SCRIPT)], {**os.environ, **env, "HOME": str(home)}
        cmd = ["docker", "run", "--rm", "--name", f"{self.project}-updater-run"]
        for source, target in (
            (self.repo, self.repo),
            (self.github, self.github),
            ("/var/run/docker.sock", "/var/run/docker.sock"),
            (self.status_dir, "/status"),
            (self.backups, "/backups"),
            (SCRIPT, "/run_update.sh"),
        ):
            cmd += ["-v", f"{source}:{target}"]
        for key, value in env.items():
            cmd += ["-e", f"{key}={value}"]
        return [*cmd, "--entrypoint", "bash", IMAGE, "/run_update.sh"], dict(os.environ)

    def update(self, tag, **extra):
        cmd, env = self.command(tag, **extra)
        result = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=240)
        self.output = result.stdout + result.stderr
        return result.returncode, self.status()

    def status(self):
        return json.loads((self.status_dir / "update_status.json").read_text())

    def running_version(self):
        return self.compose("exec", "-T", "app", "cat", "/version")

    def container(self):
        return self.compose("ps", "-q", "app")

    def head(self):
        return self.git(self.repo, "rev-parse", "HEAD")

    def backup_text(self):
        newest = sorted(self.backups.glob("pre_update_*.sql.gz"))[-1]
        if IMAGE:  # written by the container's root, for root only
            mount = f"{self.backups}:/backups:ro"
            return run(
                "docker", "run", "--rm", "-v", mount, "alpine:3", "zcat", f"/backups/{newest.name}"
            )
        return gzip.decompress(newest.read_bytes()).decode()

    def root_owned(self):
        """Files the host user could no longer change."""
        listed = self.git(self.repo, "ls-files").split("\n")
        paths = [self.repo / name for name in listed] + list((self.repo / ".git").rglob("*"))
        return [str(p) for p in paths if p.exists() and p.stat().st_uid == 0]


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    install = Install(tmp_path_factory.mktemp("updater"))
    yield install
    install.compose(
        "--profile", "test", "down", "-v", "--rmi", "local", "--timeout", "1", check=False
    )


@pytest.fixture
def install(stack):
    """The same project for every test, brought back to v1.0.0 on `main`."""
    if (stack.status_dir / "rollback.env").exists():
        (stack.status_dir / "rollback.env").unlink()
    stack.git(stack.repo, "checkout", "-qf", "main")
    stack.compose("--profile", "test", "build")
    stack.compose("up", "-d", "--timeout", "1", "--wait", "mysql", "app")
    assert stack.running_version() == "v1.0.0"
    return stack


def test_updates_across_a_rewritten_history_and_a_moved_tag(install):
    """The release shares no commits with the install, whose own tag points elsewhere."""
    install.release("v1.1.0", files={"app/extra.txt": "from the release"}, orphan=True)
    install.git(install.repo, "tag", "-f", "v1.1.0", "HEAD")
    # Local edits that git would refuse to overwrite.
    (install.repo / "app/notes.txt").write_text("my edit")
    (install.repo / "app/extra.txt").write_text("my file")

    as_root = os.geteuid() == 0
    if as_root:
        run("chown", "-R", "1234:1234", str(install.repo))

    code, status = install.update("v1.1.0")

    if as_root:
        run("git", "config", "--global", "--add", "safe.directory", str(install.repo))
    assert install.root_owned() == []
    if as_root:
        run("git", "config", "--global", "--unset-all", "safe.directory", f"^{install.repo}$")
        run("chown", "-R", "0:0", str(install.repo))

    assert (code, status["state"]) == (0, "success"), install.output
    assert status["run_id"] == "run-1"
    assert install.running_version() == "v1.1.0"
    assert "keep me" in install.backup_text()
    assert status["backup_file"].endswith(".sql.gz")
    assert (install.repo / "app/extra.txt").read_text() == "from the release"
    assert "my edit" in install.git(install.repo, "stash", "show", "-p")
    kept = list((install.repo / "backup/pre-update-files").glob("*/app/extra.txt"))
    assert [p.read_text() for p in kept] == ["my file"]
    assert not (install.status_dir / "rollback.env").exists()

    install.git(install.repo, "stash", "drop")
    shutil.rmtree(install.repo / "backup", ignore_errors=True)


@pytest.mark.parametrize(
    "broken, phase", [({"builds": False}, "build"), ({"migrates": False}, "migrate")]
)
def test_a_failure_before_the_restart_leaves_everything_as_it_was(install, broken, phase):
    install.release("v1.2.0", **broken)
    before = install.container()

    code, status = install.update("v1.2.0")

    assert (code, status["state"], status["phase"]) == (1, "failed", phase), install.output
    assert status["details"]
    assert install.container() == before
    assert install.git(install.repo, "symbolic-ref", "--short", "HEAD") == "main"
    # A later restart must not pick up the half-finished version.
    install.compose("up", "-d", "--force-recreate", "--timeout", "1", "app")
    assert install.running_version() == "v1.0.0"


def test_an_unhealthy_release_rolls_back_code_and_images(install):
    install.release("v1.3.0", healthy=False)
    before = install.head()

    code, status = install.update("v1.3.0")

    assert (code, status["state"]) == (1, "rolled_back"), install.output
    assert "app" in status["message"]
    assert install.running_version() == "v1.0.0"
    assert install.head() == before


def test_a_retry_after_a_power_cut_still_knows_the_last_good_version(install):
    install.release("v1.4.0", healthy=False)
    before = install.head()
    cmd, env = install.command("v1.4.0", UNHEALTHY_GRACE_SECONDS="50")
    process = subprocess.Popen(
        cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
    )
    deadline = time.time() + 120
    while time.time() < deadline and install.status().get("phase") != "healthcheck":
        time.sleep(0.5)
    if IMAGE:
        run("docker", "kill", f"{install.project}-updater-run")
    else:
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()
    assert install.status()["state"] == "running"  # service-api is what notices this
    assert install.running_version() == "v1.4.0"

    code, status = install.update("v1.4.0")

    assert (code, status["state"]) == (1, "rolled_back"), install.output
    assert install.running_version() == "v1.0.0"
    assert install.head() == before


def test_no_backup_means_no_update(install):
    install.release("v1.5.0")
    before = install.head()
    install.compose("stop", "--timeout", "5", "mysql")
    try:
        code, status = install.update("v1.5.0")
    finally:
        install.compose("start", "mysql")

    assert (code, status["phase"]) == (1, "backup"), install.output
    assert install.head() == before
    assert not list(install.backups.glob("*.part"))


def test_a_missing_release_or_no_network_changes_nothing(install):
    before = install.head()

    code, status = install.update("v9.9.9")

    assert (code, status["phase"]) == (1, "fetch"), install.output
    assert install.head() == before


def test_too_little_disk_space_stops_before_anything_happens(install):
    code, status = install.update("v1.0.0", MIN_FREE_MB="999999999")

    assert (code, status["phase"]) == (1, "preflight")
    assert "disk space" in status["message"]


def test_the_release_brings_its_own_updater(install):
    marker = "# updater-handoff: 1"
    script = (
        f'#!/bin/bash\n{marker}\necho "handed off $UPDATER_HANDED_OFF" > "$HOST_REPO_PATH/handed"\n'
    )
    install.release("v1.6.0", files={"services/service_updater/run_update.sh": script})

    install.update("v1.6.0")

    assert (install.repo / "handed").read_text() == "handed off 1\n"
    (install.repo / "handed").unlink()


def test_a_second_run_leaves_the_first_ones_status_alone(install):
    before = install.status()
    lock_file = install.status_dir / "update.lock"
    if not lock_file.exists():
        lock_file.touch()
    with open(lock_file) as lock:  # read-only: an earlier run made it as the container's root
        fcntl.flock(lock, fcntl.LOCK_EX)
        code, status = install.update("v1.0.0")

    assert code == 1
    assert status == before


def test_a_service_that_was_already_broken_does_not_fail_the_update(install):
    # `once` ends with an error from now on, as a service with a dead device would.
    broken = COMPOSE.replace('command: ["true"]', 'command: ["false"]')
    (install.repo / "docker-compose.yml").write_text(broken)
    install.compose("up", "-d", "once")
    install.release("v1.7.0", files={"docker-compose.yml": broken})

    code, status = install.update("v1.7.0")

    assert (code, status["state"]) == (0, "success"), install.output
    assert "once" in status["message"]
