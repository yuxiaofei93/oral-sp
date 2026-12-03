import hashlib
import importlib.util
import io
import json
import stat
import subprocess
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location("release", Path(__file__).with_name("release.py"))
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

REVISION = "b" * 40
HOST = "wishine.top"
UPLOAD = "incoming/oral-sp/upload.test1234"


def test_reuses_the_matching_package_and_rebuilds_if_corrupted(tmp_path, monkeypatch):
    builder_calls = []
    monkeypatch.setattr(tool, "ROOT", tmp_path)
    monkeypatch.setattr(tool, "run", lambda *args, **kwargs: builder_calls.append(args))
    dist = tmp_path / "dist"
    dist.mkdir()
    package = dist / f"oral-sp-{REVISION}.tar.gz"
    manifest = json.dumps({"format": 1, "revision": REVISION, "host": HOST}).encode()
    member = tarfile.TarInfo("RELEASE.json")
    member.size = len(manifest)
    with tarfile.open(package, "w:gz") as archive:
        archive.addfile(member, io.BytesIO(manifest))
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    package.with_suffix(".gz.sha256").write_text(f"{digest}  {package.name}\n")

    assert tool.package_for(REVISION, HOST) == package
    assert not builder_calls

    package.write_bytes(b"damaged release")
    assert tool.package_for(REVISION, HOST) == dist / HOST / package.name
    assert builder_calls[0][-4:] == ("--host", HOST, "--output", dist / HOST)


@pytest.fixture
def server_state():
    return SimpleNamespace(current="")


@pytest.fixture
def server_commands(monkeypatch, server_state):
    commands = []

    def record(*args, **kwargs):
        commands.append(args)
        if args[-1] == tool.CHECK_CURRENT:
            return SimpleNamespace(stdout=server_state.current)
        if "mktemp -d" in args[-1]:
            return SimpleNamespace(stdout=UPLOAD + "\n")
        return SimpleNamespace(stdout="")

    monkeypatch.setattr(tool, "run", record)

    def record_cleanup(args, **kwargs):
        commands.append(args)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(tool.subprocess, "run", record_cleanup)
    return commands


@pytest.mark.parametrize("operation", ["install", "update", "reinstall"])
def test_release_verifies_then_displays_the_exact_sudo_command(
    tmp_path, monkeypatch, capsys, server_commands, server_state, operation,
):
    package = tmp_path / f"oral-sp-{REVISION}.tar.gz"
    if operation != "install":
        server_state.current = f"/opt/oral-sp/releases/{REVISION}\n"

    def confirm(prompt):
        assert "sha256sum -c" in server_commands[-1][-1]
        assert not any("-tt" in command for command in server_commands)
        return "y"

    monkeypatch.setattr("builtins.input", confirm)
    tool.release_on_server(operation, "oral-sp", package, REVISION)

    connect, inspect, prepare_upload, upload, verify, deploy, cleanup = server_commands
    socket = connect[connect.index("-S") + 1]
    assert inspect[-1] == tool.CHECK_CURRENT
    assert prepare_upload[prepare_upload.index("-S") + 1] == socket
    assert f"ControlPath={socket}" in upload
    assert upload[-3:] == (package, package.with_suffix(".gz.sha256"), f"oral-sp:{UPLOAD}/")
    assert "-tt" in deploy
    assert f"/opt/oral-sp/releases/{REVISION}" in deploy[-1]
    assert ("python3 deploy/install-release.py bootstrap --help" in verify[-1]) == (operation != "update")
    expected = {
        "install": "sudo python3 deploy/install-release.py bootstrap",
        "update": "sudo oral-sp-release deploy",
        "reinstall": "sudo python3 deploy/uninstall-production.py --apply && sudo python3 deploy/install-release.py bootstrap",
    }[operation]
    assert expected in deploy[-1]
    preview = capsys.readouterr().out
    assert expected in preview
    if operation == "update":
        assert tool.CREATE_ADMIN not in deploy[-1] and tool.CREATE_ADMIN not in preview
    else:
        assert deploy[-1].index(f"/opt/oral-sp/releases/{REVISION}") < deploy[-1].index(tool.CREATE_ADMIN)
        assert tool.CREATE_ADMIN in preview
    assert cleanup[-4:] == ("-O", "exit", "--", "oral-sp")


def test_declining_reinstall_keeps_sudo_from_running(tmp_path, monkeypatch, server_commands):
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    tool.release_on_server("reinstall", "oral-sp", tmp_path / "release.tar.gz", REVISION)
    assert not any("-tt" in command for command in server_commands)
    assert server_commands[-1][-4:] == ("-O", "exit", "--", "oral-sp")


def test_admin_setup_failure_reports_successful_deployment_and_keeps_cleanup(
    tmp_path, monkeypatch, server_commands,
):
    record = tool.run

    def abort_admin(*args, **kwargs):
        result = record(*args, **kwargs)
        if "-tt" in args:
            assert f"{tool.CREATE_ADMIN} || exit {tool.ADMIN_SETUP_FAILED}" in args[-1]
            raise subprocess.CalledProcessError(tool.ADMIN_SETUP_FAILED, args)
        return result

    monkeypatch.setattr(tool, "run", abort_admin)
    monkeypatch.setattr("builtins.input", lambda prompt: "y")

    with pytest.raises(SystemExit, match="新站已上线，管理员创建未完成"):
        tool.release_on_server("install", "oral-sp", tmp_path / "release.tar.gz", REVISION,
                               environment='EMAIL_HOST_PASSWORD="dummy-secret"\n')

    assert server_commands[-2][-1] == f"rm -f -- {UPLOAD}/site.env"
    assert server_commands[-1][-4:] == ("-O", "exit", "--", "oral-sp")


@pytest.mark.parametrize(("operation", "current", "message"), [
    ("install", f"/opt/oral-sp/releases/{REVISION}", "空库重装请选择 reinstall"),
    ("update", "", "全新安装请选择 install"),
])
def test_incompatible_server_state_stops_before_upload(
    tmp_path, server_commands, server_state, operation, current, message,
):
    server_state.current = current
    with pytest.raises(RuntimeError, match=message):
        tool.release_on_server(operation, "oral-sp", tmp_path / "release.tar.gz", REVISION)

    connect, inspect, cleanup = server_commands
    assert "-M" in connect
    assert inspect[-1] == tool.CHECK_CURRENT
    assert cleanup[-4:] == ("-O", "exit", "--", "oral-sp")


def test_failed_server_checksum_never_reaches_confirmation(tmp_path, monkeypatch, server_commands):
    record = tool.run

    def fail_verification(*args, **kwargs):
        if "sha256sum -c" in args[-1]:
            raise subprocess.CalledProcessError(1, args)
        return record(*args, **kwargs)

    def confirm(prompt):
        pytest.fail("Reinstall was offered after the checksum failed")

    monkeypatch.setattr(tool, "run", fail_verification)
    monkeypatch.setattr("builtins.input", confirm)
    with pytest.raises(subprocess.CalledProcessError):
        tool.release_on_server("reinstall", "oral-sp", tmp_path / "release.tar.gz", REVISION)
    assert not any("-tt" in command for command in server_commands)
    assert server_commands[-1][-4:] == ("-O", "exit", "--", "oral-sp")


def test_site_env_reads_target_and_preserves_the_production_settings(tmp_path):
    source = tmp_path / "site.env"
    content = (
        '# ORALSP_SERVER=publisher@example.test\n# ORALSP_HOST=example.test\n\n'
        'EMAIL_HOST_PASSWORD="quoted password\n# ORALSP_SERVER=ignored\nsecond line"\n'
    )
    source.write_text(content)
    assert tool.read_site_settings(source, "install") == (
        {"server": "publisher@example.test", "host": "example.test"}, content,
    )
    assert tool.read_site_settings(source, "update") == (
        {"server": "publisher@example.test", "host": "example.test"}, None,
    )


def test_install_rejects_remaining_template_values_without_printing_credentials(tmp_path):
    source = tmp_path / "site.env"
    source.write_text('EMAIL_HOST_USER=__FILL_SMTP_USER__\nEMAIL_HOST_PASSWORD="dummy-secret"\n')
    with pytest.raises(ValueError, match="EMAIL_HOST_USER") as error:
        tool.read_site_settings(source, "reinstall")
    assert "dummy-secret" not in str(error.value)


@pytest.mark.parametrize(("confirmed", "fails"), [(False, False), (True, False), (True, True)])
def test_site_env_is_uploaded_only_after_confirmation_and_removed_after_use(
    tmp_path, monkeypatch, capsys, server_commands, confirmed, fails,
):
    environment = 'EMAIL_HOST_PASSWORD="dummy-secret"\n'
    package = tmp_path / f"oral-sp-{REVISION}.tar.gz"
    record = tool.run

    def capture_env(*args, **kwargs):
        if args[-1] == f"oral-sp:{UPLOAD}/site.env":
            assert args[-2].read_text() == environment
            assert stat.S_IMODE(args[-2].stat().st_mode) == 0o600
        result = record(*args, **kwargs)
        if fails and "-tt" in args:
            raise subprocess.CalledProcessError(1, args)
        return result

    def confirm(prompt):
        assert not any(command[-1] == f"oral-sp:{UPLOAD}/site.env" for command in server_commands)
        return "y" if confirmed else ""

    monkeypatch.setattr(tool, "run", capture_env)
    monkeypatch.setattr("builtins.input", confirm)
    if fails:
        with pytest.raises(subprocess.CalledProcessError):
            tool.release_on_server("install", "oral-sp", package, REVISION, environment=environment)
    else:
        tool.release_on_server("install", "oral-sp", package, REVISION, environment=environment)

    output = capsys.readouterr().out
    assert "--env site.env" in output and "dummy-secret" not in output
    uploaded = [command for command in server_commands if command[-1] == f"oral-sp:{UPLOAD}/site.env"]
    assert bool(uploaded) == confirmed
    if confirmed:
        transfer, permissions, deploy, cleanup_file, cleanup_ssh = server_commands[-5:]
        assert transfer == uploaded[0]
        assert permissions[-1] == f"chmod 600 -- {UPLOAD}/site.env"
        assert "-tt" in deploy and "--env site.env" in deploy[-1]
        assert cleanup_file[-1] == f"rm -f -- {UPLOAD}/site.env"
        assert cleanup_ssh[-4:] == ("-O", "exit", "--", "oral-sp")
    else:
        assert not any("-tt" in command for command in server_commands)
