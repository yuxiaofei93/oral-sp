import fcntl
import importlib.util
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location("uninstall_production", Path(__file__).with_name("uninstall-production.py"))
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


@pytest.fixture
def site(tmp_path):
    site = tool.ProductionUninstall(tmp_path)
    for directory in (site.app / "releases", site.data, site.config.parent, site.snippet.parent,
                      site.units, site.command.parent):
        directory.mkdir(parents=True, exist_ok=True)
    (site.app / "current").symlink_to(site.app / "releases")
    (site.data / "production.sqlite3").write_bytes(b"existing database contents")
    site.config.write_text("production configuration")
    site.config.chmod(0o600)
    site.command.write_text("release command")
    site.snippet.write_text("existing site routes")
    for unit in tool.UNITS:
        (site.units / unit).write_text(unit)
    return site


def test_uninstall_archives_production_paths_and_keeps_shared_sites(site, monkeypatch):
    shared_site = site.snippet.parent.parent / "shared-site.conf"
    shared_site.write_text(f"include {site.snippet};\n")
    commands = []

    def run(*command, **options):
        commands.append(command)
        if command[:2] == ("systemctl", "stop"):
            assert site.snippet.read_text() == tool.OFFLINE_SNIPPET
            assert site.data.is_dir()
        return SimpleNamespace(stdout=str(site.app / "current/apps/api"))

    monkeypatch.setattr(tool, "run", run)

    site.uninstall()

    archive, = site.backups.iterdir()
    assert stat.S_IMODE(archive.stat().st_mode) == 0o700
    assert (archive / "var/lib/oral-sp/production.sqlite3").read_bytes() == b"existing database contents"
    assert (archive / "etc/oral-sp/production.env").read_text() == "production configuration"
    assert stat.S_IMODE((archive / "etc/oral-sp/production.env").stat().st_mode) == 0o600
    assert (archive / "opt/oral-sp/current").is_symlink()
    assert (archive / site.snippet.name).read_text() == "existing site routes"
    assert all(not tool.present(path) for path in site.paths_to_archive)
    assert shared_site.read_text() == f"include {site.snippet};\n"
    assert ("systemctl", "disable", *tool.UNITS) in commands
    assert commands[-1] == ("systemctl", "daemon-reload")

    site.uninstall()
    assert list(site.backups.iterdir()) == [archive]


def test_uninstall_stops_before_archiving_if_nginx_validation_fails(site, monkeypatch):
    def run(*command, **options):
        if command == ("nginx", "-t"):
            raise subprocess.CalledProcessError(1, command)
        assert command[:2] == ("systemctl", "show")
        return SimpleNamespace(stdout=str(site.app / "current/apps/api"))

    monkeypatch.setattr(tool, "run", run)
    with pytest.raises(subprocess.CalledProcessError):
        site.uninstall()

    assert site.snippet.read_text() == "existing site routes"
    assert site.data.is_dir() and site.config.is_file()
    assert (site.app / "current").is_symlink()


def test_uninstall_respects_release_lock(site):
    with (site.app / ".deploy.lock").open("a") as active_release:
        fcntl.flock(active_release, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(RuntimeError, match="release operation is in progress"):
            site.uninstall()

    assert site.data.is_dir() and not site.backups.exists()


def test_uninstall_reloads_an_offline_snippet_left_by_an_interruption(site, monkeypatch):
    site.snippet.write_text(tool.OFFLINE_SNIPPET)
    commands = []

    def run(*command, **options):
        commands.append(command)
        return SimpleNamespace(stdout=str(site.app / "current/apps/api"))

    monkeypatch.setattr(tool, "run", run)
    site.uninstall()

    assert commands.index(("systemctl", "reload", "nginx")) < commands.index(("systemctl", "stop", *tool.UNITS))
    assert not site.data.exists()
