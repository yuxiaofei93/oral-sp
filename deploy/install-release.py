#!/usr/bin/env python3
import argparse
import fcntl
import hashlib
import http.client
import json
import os
import pwd
import re
import secrets
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

API = "oral-sp-api.service"
FEEDBACK = "oral-sp-ai-feedback.service"
MIGRATION = "oral-sp-migration.service"
USER = "www-data"
SYSTEMD_UNITS = Path("/etc/systemd/system")
NGINX_SNIPPET = Path("/etc/nginx/snippets/oral-sp-locations.conf")
RELEASE_COMMAND = Path("/usr/local/sbin/oral-sp-release")
PUBLIC_ROUTES = ("student/", "teacher/", "api/health/ready/")
NGINX_RELOAD_TIMEOUT_SECONDS = 10
REVISION = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
CONTENTS = ("RELEASE.json", "apps/api", "apps/web/dist", "deploy")


def run(*command, **options):
    return subprocess.run(command, check=True, **options)


def write_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def metadata(directory):
    data = json.loads((directory / "RELEASE.json").read_text())
    if not isinstance(data, dict) or data.get("format") != 1:
        raise ValueError("Invalid release metadata")
    revision, host = data.get("revision"), data.get("host")
    if not isinstance(revision, str) or not REVISION.fullmatch(revision):
        raise ValueError("Invalid release revision")
    if not isinstance(host, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", host):
        raise ValueError("Invalid release host")
    return data


def archive_member(member, directory):
    path = PurePosixPath(member.name)
    if not (member.isfile() or member.isdir()) or ".." in path.parts:
        raise ValueError(f"Unsupported archive member: {member.name}")
    if not any(path == PurePosixPath(root) or PurePosixPath(root) in path.parents for root in CONTENTS):
        raise ValueError(f"Unexpected archive member: {member.name}")
    return tarfile.data_filter(member, directory)


def check_sqlite(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as database:
        result = database.execute("PRAGMA integrity_check").fetchall()
        if result != [("ok",)]:
            raise RuntimeError(f"SQLite integrity check failed: {path}")


def ask_setting(label, default="", *, valid=None, verbatim=False):
    suffix = f" [{default}]" if default else ""
    while True:
        entered = input(f"{label}{suffix}: ")
        value = (entered if verbatim else entered.strip()) or default
        if value and (valid is None or valid(value)):
            return value
        print("请输入有效的值。")


def valid_http_url(value):
    try:
        url = urlsplit(value)
        return url.scheme in {"http", "https"} and bool(url.hostname)
    except ValueError:
        return False


def quote_environment(value):
    escaped = re.sub(r'([\\"$`])', r'\\\1', value)
    return f'"{escaped}"'


def prompt_production_settings(staging):
    manifest = metadata(staging)
    host = manifest["host"]
    template = (staging / "deploy/production.env.example").read_text(encoding="utf-8")
    defaults = dict(re.findall(r"^([A-Z][A-Z0-9_]*)=(.*)$", template, flags=re.MULTILINE))
    print(f"\n生产域名为 https://{host}，发布版本为 {manifest['revision']}。")

    smtp_host = ask_setting("SMTP 服务器地址")
    ports = {"ssl": "465", "starttls": "587", "none": "25"}
    transport = ask_setting("SMTP 加密方式（ssl / starttls / none）", "ssl", valid=ports.__contains__)
    smtp_port = ask_setting(
        "SMTP 端口", ports[transport],
        valid=lambda value: bool(re.fullmatch(r"[0-9]{1,5}", value)) and 1 <= int(value) <= 65535,
    )
    username = ask_setting("SMTP 登录账号")
    email_password = ask_setting("SMTP 密码", verbatim=True)
    sender = ask_setting("发件地址", username if "@" in username else "")
    provider = ask_setting(
        "患者模型（deepseek / openai_compatible / mock）", defaults["LLM_PROVIDER"],
        valid={"deepseek", "openai_compatible", "mock"}.__contains__,
    )
    settings = {
        "DJANGO_ALLOWED_HOSTS": f"{host},127.0.0.1",
        "DJANGO_CSRF_TRUSTED_ORIGINS": f"https://{host}",
        "EMAIL_HOST": smtp_host,
        "EMAIL_PORT": smtp_port,
        "EMAIL_HOST_USER": username,
        "EMAIL_HOST_PASSWORD": email_password,
        "DEFAULT_FROM_EMAIL": sender,
        "EMAIL_USE_SSL": str(transport == "ssl").lower(),
        "EMAIL_USE_TLS": str(transport == "starttls").lower(),
        "LLM_PROVIDER": provider,
    }
    if provider == "mock":
        for key in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
            defaults.pop(key, None)
    else:
        use_template_defaults = provider == defaults["LLM_PROVIDER"]
        settings.update({
            "LLM_BASE_URL": ask_setting(
                "模型 API 地址", defaults["LLM_BASE_URL"] if use_template_defaults else "", valid=valid_http_url,
            ),
            "LLM_MODEL": ask_setting("模型名称", defaults["LLM_MODEL"] if use_template_defaults else ""),
            "LLM_API_KEY": ask_setting("模型 API Key", verbatim=True),
        })
    for key in ("DJANGO_DEBUG", "DJANGO_SECRET_KEY", "DATABASE_URL", "MEDIA_ROOT", "AI_TEXTBOOK_DIR",
                "AI_FEEDBACK_ENABLED"):
        defaults.pop(key, None)
    defaults.update({key: quote_environment(value) for key, value in settings.items()})
    print(f"\n站点 {host}，SMTP {smtp_host}:{smtp_port}（{transport}），患者模型 {provider}。")
    return "\n".join(f"{key}={value}" for key, value in defaults.items()) + "\n"


class Installation:
    def __init__(self, root, data, backups, environment):
        self.root = root
        self.releases = root / "releases"
        self.current = root / "current"
        self.pending = root / "deployment-pending.json"
        self.migration_guard = root / "migration-in-progress"
        self.database = data / "production.sqlite3"
        self.media = data / "private-media"
        self.backups = backups
        self.environment = environment

    def active_revision(self):
        if not self.current.is_symlink():
            if self.current.exists():
                raise RuntimeError(f"Expected a release symlink at {self.current}")
            return None
        target = self.current.resolve()
        if target != self.ready_release(target.name):
            raise RuntimeError(f"Unexpected active release path: {target}")
        return target.name

    def ready_release(self, revision):
        if not REVISION.fullmatch(revision):
            raise ValueError(f"Invalid revision: {revision}")
        release = self.releases / revision
        if not (release / ".package-sha256").is_file():
            raise RuntimeError(f"Release is not installed: {revision}")
        return release

    @contextmanager
    def stage_package(self, package):
        checksum = Path(str(package) + ".sha256").read_text().split()
        if len(checksum) != 2 or checksum[1] != package.name:
            raise ValueError("The checksum file must name the uploaded package")
        with tempfile.TemporaryDirectory(dir=self.root) as directory:
            work = Path(directory)
            local_package = work / "package.tar.gz"
            shutil.copyfile(package, local_package)
            staging = work / "release"
            staging.mkdir()
            with local_package.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if digest != checksum[0]:
                    raise ValueError("Package SHA-256 does not match")
                stream.seek(0)
                with tarfile.open(fileobj=stream, mode="r:gz") as archive:
                    archive.extractall(staging, filter=archive_member)
            metadata(staging)
            for portal in ("student", "teacher"):
                frontend = staging / "apps/web/dist" / portal
                assets = re.findall(
                    rf'["\']/oral-sp/{portal}/(assets/[\w./-]+)["\']',
                    (frontend / "index.html").read_text(),
                )
                if not assets or any(
                    ".." in PurePosixPath(asset).parts or not (frontend / asset).is_file()
                    for asset in assets
                ):
                    raise ValueError(f"Invalid frontend output: {portal}")

            yield staging, digest

    def install_staged(self, staging, digest):
        revision = metadata(staging)["revision"]
        release = self.releases / revision
        stamp = release / ".package-sha256"
        if stamp.exists():
            if stamp.read_text().strip() != digest:
                raise ValueError(f"A different package is already installed for {revision}")
            return release
        if release.exists():
            if self.current.resolve() == release:
                raise RuntimeError(f"The active release is incomplete: {release}")
            shutil.rmtree(release)
        staging.chmod(0o755)
        staging.rename(release)
        python = release / ".venv/bin/python"
        api = release / "apps/api"
        run(sys.executable, "-m", "venv", release / ".venv")
        run(python, "-m", "pip", "install", "-c", api / "constraints.txt", api)
        temporary_stamp = release / ".package-sha256.tmp"
        temporary_stamp.write_text(digest + "\n")
        temporary_stamp.replace(stamp)
        return release

    def install(self, package):
        with self.stage_package(package) as (staging, digest):
            return self.install_staged(staging, digest)

    def manage(self, release, *arguments, interactive=False, migration=False):
        api = release / "apps/api"
        unit = (f"--unit={MIGRATION}",) if migration else ()
        run(
            "systemd-run", "--quiet", "--wait", "--collect",
            "--pty" if interactive else "--pipe", *unit,
            f"--uid={USER}", f"--gid={USER}",
            f"--property=EnvironmentFile={self.environment}", f"--working-directory={api}",
            "--setenv=PYTHONDONTWRITEBYTECODE=1",
            release / ".venv/bin/python", api / "manage.py", *arguments,
        )

    def check(self, release):
        self.manage(release, "shell", "-v", "0", "-c", (
            "from pathlib import Path; from django.conf import settings; "
            "from django.db import connection; "
            f"ok = (connection.vendor == 'sqlite' and Path(connection.settings_dict['NAME']) == "
            f"Path({str(self.database)!r}) and Path(settings.MEDIA_ROOT) == Path({str(self.media)!r})); "
            "raise SystemExit(0 if ok else 'Production must use the managed SQLite and media paths')"
        ))
        self.manage(release, "check", "--deploy")

    def check_units(self):
        working_directory = str(self.current / "apps/api")
        for service in (API, FEEDBACK):
            configured_directory = run(
                "systemctl", "show", "--property=WorkingDirectory", "--value", service,
                capture_output=True, text=True,
            ).stdout.strip()
            if configured_directory != working_directory:
                raise RuntimeError(f"Install the new {service} and reload systemd before deploying")

    def check_maintenance(self, host):
        for path in PUBLIC_ROUTES:
            response = self.probe_nginx(host, path, "--dump-header", "-").splitlines()
            code = response[-1] if response else "unknown"
            if code != "503" or "x-oral-sp-maintenance: 1" not in {line.lower() for line in response}:
                raise RuntimeError(f"Nginx did not enter maintenance for /oral-sp/{path} (HTTP {code})")

    def wait_for_maintenance_after_reload(self, host):
        # systemctl returns after signaling Nginx. Old workers may still accept requests briefly.
        deadline = time.monotonic() + NGINX_RELOAD_TIMEOUT_SECONDS
        while True:
            try:
                self.check_maintenance(host)
                return
            except (RuntimeError, subprocess.CalledProcessError) as error:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"Nginx did not finish switching to maintenance after reload: {error}") from error
                time.sleep(0.25)

    def probe_nginx(self, host, path, *options):
        return run(
            "curl", "--silent", "--show-error", "--output", "/dev/null", "--write-out", "%{http_code}",
            "--max-time", "5", "--noproxy", "*", "--insecure", "--resolve", f"{host}:443:127.0.0.1",
            *options, f"https://{host}/oral-sp/{path}", capture_output=True, text=True,
        ).stdout

    def bootstrap_environment(self, content):
        values = {
            "DJANGO_DEBUG": "false",
            "DJANGO_SECRET_KEY": secrets.token_hex(48),
            "DATABASE_URL": f"sqlite:///{self.database}",
            "MEDIA_ROOT": self.media,
            "AI_TEXTBOOK_DIR": self.database.parent / "textbook",
            "AI_FEEDBACK_ENABLED": "false",
        }
        self.environment.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=self.environment.parent, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                # Keep quoting and multiline values from the input EnvironmentFile. Later keys take precedence.
                stream.write(content)
                stream.write("\n\n# Generated for the fresh OralSP installation\n")
                stream.writelines(f"{key}={value}\n" for key, value in values.items())
                stream.flush()
                temporary.replace(self.environment)
            finally:
                temporary.unlink(missing_ok=True)

    def install_nginx_snippet(self, release):
        NGINX_SNIPPET.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        previous = NGINX_SNIPPET.read_bytes() if NGINX_SNIPPET.exists() else None
        previous_mode = stat.S_IMODE(NGINX_SNIPPET.stat().st_mode) if previous is not None else None
        try:
            run("install", "-m", "644", release / "deploy/nginx" / NGINX_SNIPPET.name, NGINX_SNIPPET)
            configuration = run("nginx", "-T", stdout=subprocess.PIPE, text=True).stdout
            if f"# configuration file {NGINX_SNIPPET}:" not in configuration.splitlines():
                raise RuntimeError(f"Include {NGINX_SNIPPET} in the site's HTTPS server block")
        except BaseException:
            if previous is None:
                NGINX_SNIPPET.unlink(missing_ok=True)
            else:
                NGINX_SNIPPET.write_bytes(previous)
                NGINX_SNIPPET.chmod(previous_mode)
            raise

    def bootstrap(self, package, source):
        if self.active_revision() is not None:
            raise RuntimeError("An OralSP release is already active. Use oral-sp-release deploy to update it.")
        database_files = (self.database, *(self.database.with_name(self.database.name + suffix)
                                          for suffix in ("-wal", "-shm", "-journal")))
        if any(path.exists() or path.is_symlink() for path in database_files):
            raise RuntimeError(f"Fresh installation requires an empty data directory: {self.database.parent}")
        if self.media.is_symlink() or (self.media.exists() and any(self.media.iterdir())):
            raise RuntimeError(f"Fresh installation requires an empty private media directory: {self.media}")
        if source is not None and not source.is_file():
            raise FileNotFoundError(f"Environment source is not a file: {source}")

        content = source.read_text(encoding="utf-8-sig") if source is not None else None
        if source is None and not self.environment.is_file():
            if not sys.stdin.isatty():
                raise ValueError("Run bootstrap in a terminal to answer prompts, or pass --env")
            with self.stage_package(package) as (staging, digest):
                try:
                    content = prompt_production_settings(staging)
                    print(f"\n将安装 Python 依赖、写入 {self.environment} 并初始化 {self.database}。")
                    print(f"将安装 {NGINX_SNIPPET} 和 systemd 服务，再切换站点。")
                    confirmed = input("开始首次部署？[y/N]: ").strip().lower() in {"y", "yes"}
                except (EOFError, KeyboardInterrupt):
                    confirmed = False
                if not confirmed:
                    print("已取消首次部署。")
                    return
                release = self.install_staged(staging, digest)
        else:
            release = self.install(package)
        host = metadata(release)["host"]
        print(f"Preparing fresh installation for {host}", flush=True)
        for directory in (self.database.parent, self.media):
            run("install", "-d", "-o", USER, "-g", USER, "-m", "750", directory)
        if content is not None:
            self.bootstrap_environment(content)
        self.check(release)
        self.install_nginx_snippet(release)

        for unit in (API, FEEDBACK):
            run("install", "-m", "644", release / "deploy" / unit, SYSTEMD_UNITS / unit)
        RELEASE_COMMAND.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        run("install", "-m", "755", release / "deploy/install-release.py", RELEASE_COMMAND)
        run("systemctl", "daemon-reload")
        self.check_units()
        run("systemctl", "disable", "--now", FEEDBACK)
        run("systemctl", "enable", API)
        self.transition("deploy", release=release, reload_nginx=True)

        for path in PUBLIC_ROUTES:
            status = self.probe_nginx(host, path)
            if status != "200":
                raise RuntimeError(f"Fresh release is active, but /oral-sp/{path} returned HTTP {status}")
            print(f"/oral-sp/{path}: HTTP {status}", flush=True)
        print("Fresh deployment completed. Create an administrator with oral-sp-release manage createsuperuser.")

    def snapshot(self, revision):
        label = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        with tempfile.TemporaryDirectory(prefix=".snapshot-", dir=self.backups) as directory:
            staging = Path(directory)
            if self.database.is_symlink() or self.media.is_symlink():
                raise RuntimeError("The database and media directory must use local managed paths")
            if self.database.is_file():
                copy = staging / self.database.name
                with (
                    closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)) as source,
                    closing(sqlite3.connect(copy)) as destination,
                ):
                    source.backup(destination)
                check_sqlite(copy)
            if self.media.exists():
                media = staging / self.media.name
                shutil.copytree(self.media, media, symlinks=True)
                if any(path.is_symlink() for path in media.rglob("*")):
                    raise RuntimeError("Private media must contain regular files and directories")
            write_json(staging / "snapshot.json", {"revision": revision})
            final = self.backups / label
            staging.rename(final)
        print(f"Backup: {final}", flush=True)
        return final

    def restore(self, snapshot):
        account = pwd.getpwnam(USER)
        source_db = snapshot / self.database.name
        source_media = snapshot / self.media.name
        with tempfile.TemporaryDirectory(prefix=".restore-", dir=self.database.parent) as directory:
            staging = Path(directory)
            if source_db.is_file():
                check_sqlite(source_db)
                db = staging / self.database.name
                shutil.copy2(source_db, db)
                os.chmod(db, 0o640)
                os.chown(db, account.pw_uid, account.pw_gid)
            if source_media.is_dir():
                media = staging / self.media.name
                shutil.copytree(source_media, media)
                for path in (media, *media.rglob("*")):
                    os.chown(path, account.pw_uid, account.pw_gid)
            for suffix in ("-wal", "-shm", "-journal"):
                self.database.with_name(self.database.name + suffix).unlink(missing_ok=True)
            if source_db.is_file():
                db.replace(self.database)
            else:
                self.database.unlink(missing_ok=True)
            if self.media.exists():
                self.media.rename(staging / "replaced-media")
            if source_media.is_dir():
                media.rename(self.media)

    def switch(self, revision):
        if revision is None:
            self.current.unlink(missing_ok=True)
            return
        temporary = self.root / ".current-next"
        temporary.unlink(missing_ok=True)
        temporary.symlink_to(self.ready_release(revision))
        temporary.replace(self.current)

    def stop(self):
        self.migration_guard.touch()
        load_state = run(
            "systemctl", "show", "--property=LoadState", "--value", MIGRATION, capture_output=True,
            text=True,
        ).stdout.strip()
        if load_state == "loaded":
            run("systemctl", "stop", MIGRATION)
        run("systemctl", "stop", FEEDBACK, API)

    def start(self, revision, feedback):
        self.migration_guard.unlink(missing_ok=True)
        if revision is None:
            return
        run("systemctl", "start", API)
        host = metadata(self.ready_release(revision))["host"]
        for _ in range(25):
            try:
                with closing(http.client.HTTPConnection("127.0.0.1", 8010, timeout=1)) as connection:
                    connection.request("GET", "/api/health/ready/", headers={
                        "Host": host, "X-Forwarded-Proto": "https",
                    })
                    response = connection.getresponse()
                    if response.status == 200:
                        payload = json.load(response)
                        if isinstance(payload, dict) and payload.get("database") == "ready":
                            break
            except (OSError, http.client.HTTPException, ValueError):
                pass
            time.sleep(1)
        else:
            raise RuntimeError(f"API readiness check failed for {revision}")
        if feedback:
            run("systemctl", "start", FEEDBACK)
            run("systemctl", "is-active", "--quiet", FEEDBACK)

    def recover(self):
        if not self.pending.exists():
            print("No pending deployment.")
            return
        state = json.loads(self.pending.read_text())
        for host in state["hosts"]:
            self.check_maintenance(host)
        self.stop()
        if state["snapshot"] is not None:
            self.restore(self.backups / state["snapshot"])
        self.switch(state["previous"])
        self.start(state["previous"], state["feedback"])
        self.pending.unlink()
        print(f"Recovered: {state['previous'] or 'no active release'}", flush=True)

    def transition(self, operation, release=None, snapshot=None, *, reload_nginx=False):
        previous = self.active_revision()
        feedback = any(
            subprocess.run(["systemctl", command, "--quiet", FEEDBACK], check=False).returncode == 0
            for command in ("is-enabled", "is-active")
        )
        hosts = set()
        if release is not None:
            hosts.add(metadata(release)["host"])
        if previous is not None:
            hosts.add(metadata(self.ready_release(previous))["host"])
        if not hosts:
            raise RuntimeError("No active release to back up")
        state = {"previous": previous, "snapshot": None, "feedback": feedback, "hosts": sorted(hosts)}
        write_json(self.pending, state)
        try:
            if reload_nginx:
                run("systemctl", "reload", "nginx")
                print("Waiting for Nginx maintenance routes after reload.", flush=True)
            check = self.wait_for_maintenance_after_reload if reload_nginx else self.check_maintenance
            for host in state["hosts"]:
                check(host)
        except BaseException:
            self.pending.unlink(missing_ok=True)
            raise
        try:
            self.stop()
            saved = self.snapshot(previous)
            if operation != "backup":
                state["snapshot"] = saved.name
                write_json(self.pending, state)
            target = previous
            if operation == "deploy":
                self.manage(release, "migrate", "--noinput", migration=True)
                target = release.name
            elif operation == "rollback":
                self.restore(snapshot)
                target = release.name
            self.switch(target)
            self.start(target, feedback)
            self.pending.unlink()
        except BaseException:
            if self.pending.exists():
                try:
                    self.recover()
                except (OSError, ValueError, RuntimeError, sqlite3.Error,
                        subprocess.CalledProcessError, KeyboardInterrupt) as error:
                    print(f"Recovery interrupted: {error}. Run oral-sp-release recover.", file=sys.stderr)
            raise
        print(f"Active release: {target or 'none'}", flush=True)


def interrupted(signum, frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description="Manage OralSP releases on the production host.")
    actions = parser.add_subparsers(dest="action", required=True)
    bootstrap = actions.add_parser("bootstrap", help="Install a fresh deployment with an empty SQLite database")
    bootstrap.add_argument("package", type=Path)
    bootstrap.add_argument(
        "--env", type=Path, help="Source EnvironmentFile instead of prompting on a fresh server",
    )
    actions.add_parser("deploy").add_argument("package", type=Path)
    actions.add_parser("backup")
    actions.add_parser("recover")
    actions.add_parser("rollback").add_argument("snapshot", type=Path)
    actions.add_parser("manage").add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("Run the server release tool with sudo")
    os.umask(0o022)
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGHUP, interrupted)
    app = Installation(Path("/opt/oral-sp"), Path("/var/lib/oral-sp"),
                       Path("/var/backups/oral-sp"), Path("/etc/oral-sp/production.env"))
    app.releases.mkdir(parents=True, exist_ok=True)
    app.backups.mkdir(mode=0o700, parents=True, exist_ok=True)
    app.backups.chmod(0o700)
    with (app.root / ".deploy.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Another release operation is in progress") from error
        if args.action == "recover":
            if app.pending.exists():
                app.check_units()
            app.recover()
            return
        if app.pending.exists():
            raise RuntimeError("A deployment is pending. Run oral-sp-release recover first.")
        if args.action == "bootstrap":
            app.bootstrap(args.package, args.env)
            return
        if args.action == "manage":
            revision = app.active_revision()
            if revision is None:
                raise RuntimeError("No active release")
            app.manage(app.ready_release(revision), *args.arguments, interactive=sys.stdin.isatty())
            return
        run("nginx", "-t")
        app.check_units()
        if args.action == "deploy":
            release = app.install(args.package)
            if app.active_revision() == release.name:
                print(f"Already active: {release.name}")
                return
            app.check(release)
            app.transition("deploy", release=release)
        elif args.action == "backup":
            app.transition("backup")
        else:
            snapshot = args.snapshot.resolve(strict=True)
            if snapshot.parent != app.backups:
                raise ValueError(f"Choose a snapshot directly under {app.backups}")
            revision = json.loads((snapshot / "snapshot.json").read_text())["revision"]
            if revision is None:
                raise ValueError("This snapshot has no associated release")
            release = app.ready_release(revision)
            app.check(release)
            app.transition("rollback", release=release, snapshot=snapshot)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, sqlite3.Error, tarfile.TarError,
            subprocess.CalledProcessError, KeyboardInterrupt) as error:
        sys.exit(f"Release failed: {error or type(error).__name__}")
