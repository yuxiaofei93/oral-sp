import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import stat
import tarfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location("install_release", Path(__file__).with_name("install-release.py"))
release_tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_tool)

OLD = "a" * 40
NEW = "b" * 40
HOST = "example.test"


def installed(app, revision):
    directory = app.releases / revision
    directory.mkdir()
    (directory / ".package-sha256").write_text("checked\n")
    release_tool.write_json(directory / "RELEASE.json", {"format": 1, "revision": revision, "host": HOST})
    return directory


def records(path, value=None):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS records (value TEXT NOT NULL)")
        if value is not None:
            db.execute("INSERT INTO records VALUES (?)", (value,))
        return [row[0] for row in db.execute("SELECT value FROM records ORDER BY rowid")]


@pytest.fixture
def app(tmp_path, monkeypatch):
    instance = release_tool.Installation(tmp_path / "app", tmp_path / "data", tmp_path / "backups", tmp_path / "env")
    instance.releases.mkdir(parents=True)
    instance.backups.mkdir()
    instance.media.mkdir(parents=True)
    monkeypatch.setattr(release_tool.pwd, "getpwnam", lambda _: SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid()))
    monkeypatch.setattr(release_tool.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=1))
    monkeypatch.setattr(instance, "check_maintenance", lambda host: instance.pending.stat())
    monkeypatch.setattr(instance, "stop", lambda: instance.migration_guard.touch())
    monkeypatch.setattr(instance, "start", lambda revision, feedback: instance.migration_guard.unlink())
    return instance


def test_release_backup_success_and_manual_rollback(app, monkeypatch):
    installed(app, OLD)
    app.switch(OLD)
    release = installed(app, NEW)
    attachment = app.media / "case.txt"
    attachment.write_text("old attachment")
    records(app.database, "before deploy")

    def migrate(directory, *args, **kwargs):
        assert directory == release
        assert app.active_revision() == OLD
        assert app.pending.exists() and app.migration_guard.exists()
        assert args == ("migrate", "--noinput") and kwargs["migration"]
        records(app.database, "migration")
        attachment.write_text("new attachment")

    monkeypatch.setattr(app, "manage", migrate)
    app.transition("deploy", release=release)
    assert app.active_revision() == NEW
    assert not app.pending.exists()
    snapshot, = app.backups.iterdir()
    assert records(snapshot / app.database.name) == ["before deploy"]
    assert (snapshot / app.media.name / attachment.name).read_text() == "old attachment"

    records(app.database, "after launch")
    app.transition("rollback", release=app.ready_release(OLD), snapshot=snapshot)
    assert app.active_revision() == OLD
    assert records(app.database) == ["before deploy"]
    assert attachment.read_text() == "old attachment"
    latest_snapshot, = set(app.backups.iterdir()) - {snapshot}
    assert records(latest_snapshot / app.database.name) == ["before deploy", "migration", "after launch"]


@pytest.mark.parametrize("failure", ["migration", "readiness"])
def test_failed_deploy_keeps_previous_code_and_data(app, monkeypatch, failure):
    app.switch(installed(app, OLD).name)
    release = installed(app, NEW)
    records(app.database, "before deploy")

    def migrate(*args, **kwargs):
        records(app.database, "changed by migration")
        (app.media / "temporary.txt").touch()
        if failure == "migration":
            raise RuntimeError("migration failed")

    def start(revision, feedback):
        app.migration_guard.unlink()
        if revision == NEW:
            raise RuntimeError("readiness failed")

    monkeypatch.setattr(app, "manage", migrate)
    monkeypatch.setattr(app, "start", start)
    with pytest.raises(RuntimeError, match=f"{failure} failed"):
        app.transition("deploy", release=release)
    assert app.active_revision() == OLD
    assert records(app.database) == ["before deploy"]
    assert not list(app.media.iterdir())
    assert not app.pending.exists()


def test_recovers_interrupted_first_install(app):
    release = installed(app, NEW)
    snapshot = app.snapshot(None)
    release_tool.write_json(app.pending, {"previous": None, "snapshot": snapshot.name, "feedback": False, "hosts": [HOST]})
    records(app.database, "unfinished install")
    app.switch(release.name)

    app.recover()

    assert app.active_revision() is None
    assert not app.database.exists() and not app.pending.exists()


def test_backup_includes_committed_wal_data(app):
    app.switch(installed(app, OLD).name)
    with closing(sqlite3.connect(app.database)) as database:
        assert database.execute("PRAGMA journal_mode=wal").fetchone() == ("wal",)
        database.execute("PRAGMA wal_autocheckpoint=0")
        with database:
            database.execute("CREATE TABLE records (value TEXT NOT NULL)")
            database.execute("INSERT INTO records VALUES ('committed to WAL')")
        assert app.database.with_name(app.database.name + "-wal").stat().st_size > 0

        app.transition("backup")

    snapshot, = app.backups.iterdir()
    assert records(snapshot / app.database.name) == ["committed to WAL"]
    assert app.active_revision() == OLD
    assert not app.pending.exists()


def test_recovery_can_be_retried_if_the_old_service_fails_to_start(app, monkeypatch):
    app.switch(installed(app, OLD).name)
    records(app.database, "before update")
    snapshot = app.snapshot(OLD)
    release_tool.write_json(app.pending, {"previous": OLD, "snapshot": snapshot.name, "feedback": False, "hosts": [HOST]})
    records(app.database, "incomplete update")

    def fail_start(revision, feedback):
        app.migration_guard.unlink()
        raise RuntimeError("old service failed to start")

    start = app.start
    monkeypatch.setattr(app, "start", fail_start)
    with pytest.raises(RuntimeError, match="old service failed"):
        app.recover()
    assert app.pending.exists()
    assert records(app.database) == ["before update"]

    monkeypatch.setattr(app, "start", start)
    app.recover()
    assert app.active_revision() == OLD and not app.pending.exists()


def test_maintenance_failure_does_not_take_backup_or_stop_services(app, monkeypatch):
    release = installed(app, NEW)

    def fail_maintenance(host):
        raise RuntimeError("Nginx failed to enter maintenance")

    monkeypatch.setattr(app, "check_maintenance", fail_maintenance)
    with pytest.raises(RuntimeError, match="Nginx failed"):
        app.transition("deploy", release=release)
    assert not app.pending.exists() and not app.migration_guard.exists()
    assert not list(app.backups.iterdir())


def test_fresh_deployment_waits_for_old_nginx_workers_to_stop_serving_410(app, monkeypatch):
    release = installed(app, NEW)
    events = []

    def reload_nginx(*args, **kwargs):
        assert args == ("systemctl", "reload", "nginx")
        assert app.pending.is_file()
        events.append("reload")

    def check(host):
        assert host == HOST and app.pending.is_file()
        if "waiting" not in events:
            events.append("old 410 response")
            raise RuntimeError("Nginx did not enter maintenance for /oral-sp/student/ (HTTP 410)")
        events.append("maintenance 503 response")

    stop = app.stop

    def stop_services():
        events.append("stop services")
        stop()

    def migrate(directory, *args, **kwargs):
        events.append("migrate")
        records(app.database, "fresh migration")

    monkeypatch.setattr(release_tool, "run", reload_nginx)
    monkeypatch.setattr(release_tool, "time", SimpleNamespace(
        monotonic=lambda: 0,
        sleep=lambda seconds: events.append("waiting"),
    ))
    monkeypatch.setattr(app, "check_maintenance", check)
    monkeypatch.setattr(app, "stop", stop_services)
    monkeypatch.setattr(app, "manage", migrate)

    app.transition("deploy", release=release, reload_nginx=True)

    assert events == ["reload", "old 410 response", "waiting", "maintenance 503 response", "stop services", "migrate"]
    assert records(app.database) == ["fresh migration"]
    assert app.active_revision() == NEW and not app.pending.exists()


def test_nginx_reload_timeout_does_not_start_migrations(app, monkeypatch):
    release = installed(app, NEW)
    clock = iter((0, release_tool.NGINX_RELOAD_TIMEOUT_SECONDS))

    def check(host):
        raise RuntimeError("Nginx did not enter maintenance for /oral-sp/student/ (HTTP 410)")

    monkeypatch.setattr(release_tool, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(release_tool, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    monkeypatch.setattr(app, "check_maintenance", check)

    with pytest.raises(RuntimeError, match="after reload:.*HTTP 410"):
        app.transition("deploy", release=release, reload_nginx=True)

    assert not app.pending.exists() and not app.migration_guard.exists()
    assert not app.database.exists() and app.active_revision() is None


def test_nginx_maintenance_probe_requires_expected_header(app, monkeypatch):
    probe = release_tool.Installation.check_maintenance
    headers = "HTTP/1.1 503 Service Unavailable\n\n503"
    monkeypatch.setattr(release_tool, "run", lambda *args, **kwargs: SimpleNamespace(stdout=headers))
    with pytest.raises(RuntimeError, match="did not enter maintenance"):
        probe(app, HOST)

    headers = "HTTP/1.1 503 Service Unavailable\nX-Oral-SP-Maintenance: 1\n\n503"
    probe(app, HOST)


def test_bootstrap_sets_up_an_empty_site_before_starting_services(app, tmp_path, monkeypatch):
    package = tmp_path / "package.tar.gz"
    env_source = tmp_path / "original.env"
    source_text = (
        'EMAIL_HOST_PASSWORD="text with # and $\nsecond line"\n'
        'LLM_PROVIDER=deepseek\nDATABASE_URL=sqlite:////old/oral-sp.sqlite3\n'
    )
    env_source.write_text(source_text)
    release = installed(app, NEW)
    files = release / "deploy"
    (files / "nginx").mkdir(parents=True)
    for name in (release_tool.API, release_tool.FEEDBACK, "install-release.py", "nginx/oral-sp-locations.conf"):
        (files / name).write_text(name)
    nginx = tmp_path / "nginx" / "oral-sp-locations.conf"
    units = tmp_path / "systemd"
    executable = tmp_path / "sbin" / "oral-sp-release"
    units.mkdir()
    monkeypatch.setattr(release_tool, "NGINX_SNIPPET", nginx)
    monkeypatch.setattr(release_tool, "SYSTEMD_UNITS", units)
    monkeypatch.setattr(release_tool, "RELEASE_COMMAND", executable)
    events = []

    def run(*args, **kwargs):
        events.append(args)
        if args[:2] == ("nginx", "-T"):
            assert nginx.is_file() and not (units / release_tool.API).exists()
            return SimpleNamespace(stdout=f"# configuration file {nginx}:\n")
        if args[:2] == ("install", "-m"):
            shutil.copyfile(*args[-2:])
        if args == ("systemctl", "reload", "nginx"):
            assert app.pending.is_file() and not app.database.exists()
        return SimpleNamespace(stdout="")

    def preflight(directory):
        assert directory == release and not app.database.exists()
        assert not nginx.exists()
        assert app.environment.read_text().startswith(source_text)
        assert f"DATABASE_URL=sqlite:///{app.database}\n" in app.environment.read_text()
        assert "AI_FEEDBACK_ENABLED=false\n" in app.environment.read_text()
        secret = app.environment.read_text().split("DJANGO_SECRET_KEY=", 1)[1].splitlines()[0]
        assert len(secret) == 96
        assert stat.S_IMODE(app.environment.stat().st_mode) == 0o600

    def migrate(directory, *args, **kwargs):
        assert directory == release and not app.database.exists()
        assert (units / release_tool.API).is_file() and executable.is_file()
        records(app.database, "first migration")

    monkeypatch.setattr(release_tool, "run", run)
    monkeypatch.setattr(app, "install", lambda supplied: release if supplied == package else None)
    monkeypatch.setattr(app, "check", preflight)
    monkeypatch.setattr(app, "check_units", lambda: None)
    monkeypatch.setattr(app, "manage", migrate)
    monkeypatch.setattr(app, "probe_nginx", lambda host, path: "200")

    app.bootstrap(package, env_source)

    assert ("systemctl", "enable", release_tool.API) in events
    assert ("systemctl", "reload", "nginx") in events
    assert env_source.read_text() == source_text
    assert records(app.database) == ["first migration"]
    assert app.active_revision() == NEW
    assert not app.pending.exists()


@pytest.mark.parametrize("existing", ["release", "database", "media"])
def test_bootstrap_refuses_existing_installation_state(app, tmp_path, existing):
    if existing == "release":
        app.switch(installed(app, OLD).name)
    elif existing == "database":
        records(app.database, "existing record")
    else:
        (app.media / "existing.txt").write_text("existing attachment")

    with pytest.raises(RuntimeError, match="already active|requires an empty"):
        app.bootstrap(tmp_path / "nonexistent.tar.gz", None)
    assert not app.environment.exists()


def test_bootstrap_nginx_validation_preserves_previous_snippet(app, tmp_path, monkeypatch):
    nginx = tmp_path / "oral-sp-locations.conf"
    nginx.write_bytes(b"original nginx configuration")
    nginx.chmod(0o600)
    monkeypatch.setattr(release_tool, "NGINX_SNIPPET", nginx)

    def run(*args, **kwargs):
        if args[:2] == ("install", "-m"):
            nginx.write_bytes(b"candidate configuration")
            nginx.chmod(0o644)
        return SimpleNamespace(stdout="The HTTPS host is missing the snippet.")

    monkeypatch.setattr(release_tool, "run", run)
    with pytest.raises(RuntimeError, match="HTTPS server block"):
        app.install_nginx_snippet(tmp_path / "release")
    assert nginx.read_bytes() == b"original nginx configuration"
    assert stat.S_IMODE(nginx.stat().st_mode) == 0o600


def write_bundle(directory, revision, *, extra="", archive_name="package.tar.gz"):
    source = directory / "source"
    source.mkdir(exist_ok=True)
    manifest = source / "RELEASE.json"
    manifest.write_text(json.dumps({"format": 1, "revision": revision, "host": HOST}))
    page = source / "index.html"
    asset = source / "index.js"
    asset.write_text("// Simulated frontend bundle\n")
    package = directory / archive_name
    with tarfile.open(package, "w:gz") as archive:
        archive.add(manifest, arcname="RELEASE.json")
        archive.add(Path(__file__).with_name("production.env.example"), arcname="deploy/production.env.example")
        for portal in ("student", "teacher"):
            page.write_text(f'<script src="/oral-sp/{portal}/assets/index.js"></script>{extra}')
            archive.add(page, arcname=f"apps/web/dist/{portal}/index.html")
            archive.add(asset, arcname=f"apps/web/dist/{portal}/assets/index.js")
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    Path(str(package) + ".sha256").write_text(f"{digest}  {package.name}\n")
    return package


@pytest.mark.parametrize("confirmed", [False, True])
def test_interactive_bootstrap_prompts_before_installing(app, tmp_path, monkeypatch, capsys, confirmed):
    package = write_bundle(tmp_path, NEW)
    password = ' mail $"\\` '
    api_key = " key$prefix "
    answers = iter(("smtp.example.test", "starttls", "70000", "", "user@example.test", password, "",
                    "openai_compatible", "invalid-url", "https://models.example.test/v1", "example-model",
                    api_key, "y" if confirmed else ""))
    prompts = []
    prepared = []

    def respond(prompt):
        prompts.append(prompt)
        assert not app.environment.exists() and not prepared
        return next(answers)

    def install_staged(staging, digest):
        assert prompts[-1].startswith("开始首次部署")
        assert release_tool.metadata(staging)["revision"] == NEW
        prepared.append(digest)
        return installed(app, NEW)

    monkeypatch.setattr(release_tool.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", respond)
    monkeypatch.setattr(app, "install_staged", install_staged)
    monkeypatch.setattr(app, "check", lambda release: None)
    monkeypatch.setattr(app, "install_nginx_snippet", lambda release: None)
    monkeypatch.setattr(app, "check_units", lambda: None)
    monkeypatch.setattr(app, "transition", lambda *args, release, **kwargs: app.switch(release.name))
    monkeypatch.setattr(app, "probe_nginx", lambda host, path: "200")
    monkeypatch.setattr(release_tool, "RELEASE_COMMAND", tmp_path / "sbin/oral-sp-release")

    app.bootstrap(package, None)

    assert "SMTP 密码: " in prompts and "模型 API Key: " in prompts
    assert prompts.count("SMTP 端口 [587]: ") == 2
    assert prompts.count("模型 API 地址: ") == 2
    printed = capsys.readouterr().out
    assert password not in printed and api_key not in printed
    if confirmed:
        content = app.environment.read_text()
        assert 'EMAIL_HOST_PASSWORD=" mail \\$\\"\\\\\\` "\n' in content
        assert 'LLM_API_KEY=" key\\$prefix "\n' in content
        assert 'EMAIL_USE_TLS="true"\n' in content
        assert 'EMAIL_PORT="587"\n' in content
        assert f'DJANGO_ALLOWED_HOSTS="{HOST},127.0.0.1"\n' in content
        assert content.count("DJANGO_SECRET_KEY=") == 1
        assert app.active_revision() == NEW
    else:
        assert not prepared and not app.environment.exists()
        assert app.active_revision() is None


def test_interactive_bootstrap_without_terminal_requests_env_file(app, tmp_path, monkeypatch):
    monkeypatch.setattr(release_tool.sys, "stdin", SimpleNamespace(isatty=lambda: False))
    with pytest.raises(ValueError, match="pass --env"):
        app.bootstrap(tmp_path / "package.tar.gz", None)


def test_mock_provider_skips_model_credentials(app, monkeypatch):
    staging = installed(app, NEW)
    (staging / "deploy").mkdir()
    shutil.copyfile(Path(__file__).with_name("production.env.example"), staging / "deploy/production.env.example")
    answers = iter(("smtp.example.test", "", "", "user@example.test", "password", "", "mock"))
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    content = release_tool.prompt_production_settings(staging)

    assert 'LLM_PROVIDER="mock"\n' in content
    assert "LLM_API_KEY=" not in content
    assert 'EMAIL_USE_SSL="true"\n' in content


def test_package_validation_and_same_revision_reuse(app, tmp_path):
    package = write_bundle(tmp_path, NEW)
    release = app.install(package)
    assert release == app.ready_release(NEW)
    assert app.install(package) == release
    with pytest.raises(ValueError, match="different package"):
        app.install(write_bundle(tmp_path, NEW, extra="different"))

    package.write_bytes(b"damaged upload")
    with pytest.raises(ValueError, match="SHA-256"):
        app.install(package)


def test_rejects_non_release_files_and_paths():
    for name in (".env.production", "apps/api/../credentials", "/apps/api/credentials"):
        with pytest.raises(ValueError):
            release_tool.archive_member(tarfile.TarInfo(name), "/unused")
    media_link = tarfile.TarInfo("apps/api/escape")
    media_link.type = tarfile.SYMTYPE
    with pytest.raises(ValueError):
        release_tool.archive_member(media_link, "/unused")
