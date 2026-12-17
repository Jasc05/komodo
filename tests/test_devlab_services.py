"""Acciones 16 a 20 de extremo a extremo: SSH real contra dev_lab (servicios y explorador de carpeta)."""

from __future__ import annotations

import socket
import tempfile
import time
from pathlib import Path

import pytest

from komodo.config.constants import REMOTE_BASE_LINUX, REMOTE_BASE_WINDOWS
from komodo.config.paths import set_custom_data_dir
from komodo.core.models import Credentials, Device, OSKind, StudentIdentity
from komodo.core.results import ErrorCode, Status
from komodo.services import service_admin_service as sas
from komodo.services.file_explorer_service import FileExplorerService
from komodo.services.folder_service import FolderService
from komodo.services.host_keys import HostKeyManager
from komodo.services.service_admin_service import ActionOutcome, ServiceAdminService
from komodo.services.session_manager import SessionManager
from tools.dev_lab import service_fixtures as svcfx
from tools.dev_lab.server import DEV_PASSWORD, SANDBOX_DIR, DevLabManager

WIN = Device(id="bossgame", name="bossgame", ip="127.0.0.1", port=2201, os_kind=OSKind.WINDOWS, protocol="ssh")
PI1 = Device(id="raspi01", name="raspi01", ip="127.0.0.1", port=2202, os_kind=OSKind.LINUX)
PI3 = Device(id="raspi03", name="raspi03", ip="127.0.0.1", port=2204, os_kind=OSKind.LINUX)
LINUX_PRACTICE = [svcfx.PRACTICE_LINUX]
WIN_PRACTICE = [svcfx.PRACTICE_WINDOWS]
ID = StudentIdentity("Javier Sánchez", "2GS231", "JSanchez", True, "S-SVC-1")


def _connect(dev: Device) -> None:
    creds = Credentials("adminlab", DEV_PASSWORD)
    res = SessionManager.instance().connect(dev, creds, timeout=3.0)
    if res.error and res.error.code == ErrorCode.HOST_KEY_UNKNOWN:
        HostKeyManager.save_host_key(res.result["host"], res.result["key"])
        res = SessionManager.instance().connect(dev, creds, timeout=3.0)
    assert res.status == Status.OK


def _sandbox(target: str) -> Path:
    base = SANDBOX_DIR / target
    return base if base.exists() else Path(tempfile.gettempdir()) / "komodo_sandbox" / target


def _port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1.0)
        return s.connect_ex(("127.0.0.1", port)) == 0


@pytest.fixture(scope="module")
def lab(tmp_path_factory: pytest.TempPathFactory):
    set_custom_data_dir(tmp_path_factory.mktemp("devlab_services"))
    manager = DevLabManager()
    manager.start()
    time.sleep(0.5)
    for dev in (WIN, PI1, PI3):
        _connect(dev)
    yield manager
    SessionManager.instance().disconnect_all()
    manager.stop()


@pytest.fixture(autouse=True)
def _fast_polling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sas, "SERVICE_WAIT_S", 3)
    monkeypatch.setattr(sas, "SERVICE_POLL_S", 0.2)


def _control(dev, action, name, practice, **kw):
    return ServiceAdminService.control(dev, action, name, practice, **kw)


def _states(res) -> dict:
    return {i.name: i for i in res.result.items}


# ----------------------------------------------------------------------------- 16


def test_list_services_linux_and_windows_show_real_state(lab) -> None:
    lin = ServiceAdminService.list_services(PI1, LINUX_PRACTICE)
    assert lin.status == Status.OK and lin.verified and lin.executed
    items = _states(lin)
    assert len(items) == 11  # 10 habituales + el de práctica
    assert items["ssh"].state.value == "active" and items["ssh"].state_raw == "active (running)"
    assert items["avahi-daemon"].state.value == "inactive"
    assert items[svcfx.PRACTICE_LINUX].pid
    win = ServiceAdminService.list_services(WIN, WIN_PRACTICE)
    wi = _states(win)
    assert wi["WinRM"].state_raw == "Running" and wi["Spooler"].state_raw == "Stopped"
    assert wi[svcfx.PRACTICE_WINDOWS].start_mode == "Auto"


def test_list_services_unknown_service_is_not_found_not_inactive(lab) -> None:
    res = ServiceAdminService.list_services(PI1, ["servicio-que-no-existe"])
    assert _states(res)["servicio-que-no-existe"].state.value == "not_found"


def test_list_without_session_fails_honestly(lab) -> None:
    ghost = Device(id="nadie", name="nadie", ip="127.0.0.1", port=2299, os_kind=OSKind.LINUX)
    res = ServiceAdminService.list_services(ghost, [])
    assert res.error.code == ErrorCode.NO_SESSION and res.executed is False


# ----------------------------------------------------------------------------- 17 / 18 / 19


def test_stop_start_restart_linux_with_state_and_port_evidence(lab) -> None:
    port = svcfx.PRACTICE_PORTS["raspi03"]
    assert _port_open(port)

    stopped = _control(PI3, "stop", svcfx.PRACTICE_LINUX, LINUX_PRACTICE, port=port)
    assert stopped.status == Status.OK and stopped.executed and stopped.verified
    data = stopped.result
    assert data.outcome == ActionOutcome.VERIFIED and data.before.state_raw == "active (running)"
    assert data.after.state_raw == "inactive (dead)" and data.exit_code == 0
    assert data.port.label == "Cerrado" and data.port.consistent is True
    assert not _port_open(port)

    started = _control(PI3, "start", svcfx.PRACTICE_LINUX, LINUX_PRACTICE, port=port)
    assert started.verified and started.result.after.state_raw == "active (running)"
    assert started.result.port.label == "Abierto" and started.result.port.consistent
    assert "pasó de" in started.notes[0]

    pid_before = ServiceAdminService.list_services(PI3, LINUX_PRACTICE).result.items[-1].pid
    restarted = _control(PI3, "restart", svcfx.PRACTICE_LINUX, LINUX_PRACTICE, port=port)
    assert restarted.verified and restarted.result.after.pid != pid_before
    assert "reinició" in restarted.notes[0]


def test_start_when_already_active_sends_nothing(lab) -> None:
    res = _control(PI1, "start", svcfx.PRACTICE_LINUX, LINUX_PRACTICE)
    assert res.status == Status.OK and res.executed is False and res.verified is True
    assert res.result.outcome == ActionOutcome.UNCHANGED and res.result.sent is False
    stopped = _control(PI1, "stop", svcfx.PRACTICE_LINUX, LINUX_PRACTICE)
    assert stopped.verified
    again = _control(PI1, "stop", svcfx.PRACTICE_LINUX, LINUX_PRACTICE)
    assert again.executed is False and again.result.outcome == ActionOutcome.UNCHANGED
    assert _control(PI1, "start", svcfx.PRACTICE_LINUX, LINUX_PRACTICE).verified  # restaurar


@pytest.mark.parametrize("name", ["ssh", "sshd", "ssh.service", "systemd-journald", "cron", "otro-servicio", "x; reboot"])
def test_protected_unauthorized_and_malicious_names_never_reach_the_device(lab, name: str) -> None:
    before = ServiceAdminService.list_services(PI1, LINUX_PRACTICE)
    res = _control(PI1, "stop", name, LINUX_PRACTICE + ["otro-servicio"][:0] + ["ssh", "cron", "x; reboot"])
    assert res.status == Status.ERROR and res.executed is False
    assert res.error.code == ErrorCode.INVALID_INPUT
    after = ServiceAdminService.list_services(PI1, LINUX_PRACTICE)
    assert [i.state_raw for i in before.result.items] == [i.state_raw for i in after.result.items]


def test_authorized_but_missing_service_reports_not_found(lab) -> None:
    res = _control(PI1, "start", "fantasma", ["fantasma"])
    assert res.status == Status.ERROR and res.executed is False
    assert res.result.outcome == ActionOutcome.NOT_FOUND


def test_exit_code_zero_is_not_proof_of_active(lab, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _control(PI1, "stop", svcfx.PRACTICE_LINUX, LINUX_PRACTICE).verified
    monkeypatch.setenv("DEVLAB_FAULT_SERVICE_NOSTART", "1")
    res = _control(PI1, "start", svcfx.PRACTICE_LINUX, LINUX_PRACTICE)
    assert res.result.exit_code == 0  # el equipo dijo «bien»…
    assert res.status == Status.ERROR and res.verified is False and res.executed is True
    assert res.result.outcome == ActionOutcome.NOT_REACHED
    assert "código de salida" in res.error.user_message  # …y la app no lo da por bueno
    monkeypatch.delenv("DEVLAB_FAULT_SERVICE_NOSTART")
    assert _control(PI1, "start", svcfx.PRACTICE_LINUX, LINUX_PRACTICE).verified


def test_restart_that_does_not_change_pid_is_not_claimed_verified(lab, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEVLAB_FAULT_SERVICE_NOSTART", "1")
    res = _control(PI1, "restart", svcfx.PRACTICE_LINUX, LINUX_PRACTICE)
    assert res.status == Status.WARNING and res.verified is False
    assert res.result.outcome == ActionOutcome.UNVERIFIABLE


def test_permission_denied_retries_once_with_sudo_n(lab, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cuenta restringida: la orden directa se rechaza y se reintenta UNA vez con «sudo -n», dejando constancia."""
    monkeypatch.setenv("DEVLAB_SERVICE_NEEDS_SUDO", "1")
    res = _control(PI1, "stop", svcfx.PRACTICE_LINUX, LINUX_PRACTICE)
    assert res.verified and res.result.command.startswith("sudo -n systemctl stop")
    assert res.result.response_first_try and any("sudo -n" in n for n in res.notes)
    ok = _control(PI1, "stop", svcfx.PRACTICE_LINUX, LINUX_PRACTICE, use_sudo=True)
    assert ok.verified and ok.result.command.startswith("sudo -n systemctl stop")
    monkeypatch.delenv("DEVLAB_SERVICE_NEEDS_SUDO")
    assert _control(PI1, "start", svcfx.PRACTICE_LINUX, LINUX_PRACTICE).verified


def test_transition_is_observed_while_service_starts(lab, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _control(PI1, "stop", svcfx.PRACTICE_LINUX, LINUX_PRACTICE).verified
    monkeypatch.setenv("DEVLAB_SERVICE_DELAY", "1.0")
    res = _control(PI1, "start", svcfx.PRACTICE_LINUX, LINUX_PRACTICE)
    labels = [t[1] for t in res.result.transitions]
    assert labels[0].startswith("activating") and labels[-1] == "active (running)", labels
    assert res.verified


def test_windows_service_control_and_access_denied(lab, monkeypatch: pytest.MonkeyPatch) -> None:
    stopped = _control(WIN, "stop", svcfx.PRACTICE_WINDOWS, WIN_PRACTICE, port=svcfx.PRACTICE_PORTS["bossgame"])
    assert stopped.verified and stopped.result.after.state_raw == "Stopped"
    assert stopped.result.command == "Stop-Service -Name 'SemestralTCP'"
    assert stopped.result.port.label == "Cerrado"
    monkeypatch.setenv("DEVLAB_FAULT_SERVICE_DENIED", "1")
    denied = _control(WIN, "start", svcfx.PRACTICE_WINDOWS, WIN_PRACTICE)
    assert denied.error.code == ErrorCode.PERMISSION_DENIED
    monkeypatch.delenv("DEVLAB_FAULT_SERVICE_DENIED")
    started = _control(WIN, "start", svcfx.PRACTICE_WINDOWS, WIN_PRACTICE)
    assert started.verified and started.result.before.state_raw == "Stopped"
    restarted = _control(WIN, "restart", svcfx.PRACTICE_WINDOWS, WIN_PRACTICE)
    assert restarted.verified and restarted.result.after.pid != started.result.after.pid


# ----------------------------------------------------------------------------- 20


@pytest.fixture()
def student_dirs(lab):
    """Prepara la carpeta del estudiante en raspi01 y bossgame (Acción 7) y devuelve sus sandboxes."""
    for dev in (PI1, WIN):
        assert FolderService.prepare_remote_device(dev, ID).status == Status.OK
    return _sandbox("raspi01") / "JSanchez", _sandbox("bossgame") / "JSanchez"


def _list(dev, base, rel=None):
    return FileExplorerService.list_remote(dev, "JSanchez", base, rel or [])


def test_explorer_lists_names_types_and_sizes_on_both_systems(lab, student_dirs) -> None:
    lin_dir, win_dir = student_dirs
    (lin_dir / "Archivos" / "nota.txt").write_text("hola mundo", encoding="utf-8")
    (win_dir / "Archivos" / "nota.txt").write_text("hola mundo", encoding="utf-8")
    for dev, base in ((PI1, REMOTE_BASE_LINUX), (WIN, REMOTE_BASE_WINDOWS)):
        root = _list(dev, base)
        assert root.status == Status.OK and root.verified
        kinds = {e.name: e.kind.value for e in root.result.entries}
        assert kinds["Archivos"] == "folder" and kinds["identificacion.txt"] == "file"
        sub = _list(dev, base, ["Archivos"])
        files = {e.name: e for e in sub.result.entries}
        assert files["nota.txt"].size_b == 10 and files["nota.txt"].modified
        assert sub.result.relative == ["Archivos"] and sub.result.path.endswith("Archivos")


def test_explorer_blocks_symlink_escape_and_allows_internal_links(lab, student_dirs, tmp_path: Path) -> None:
    lin_dir, win_dir = student_dirs
    outside = tmp_path / "secreto"
    outside.mkdir()
    (outside / "clave.txt").write_text("no debe verse")
    for folder in (lin_dir, win_dir):
        for name in ("escape", "interno"):
            link = folder / name
            if link.is_symlink():
                link.unlink()
        (folder / "escape").symlink_to(outside)
        (folder / "interno").symlink_to(folder / "Archivos")
    for dev, base in ((PI1, REMOTE_BASE_LINUX), (WIN, REMOTE_BASE_WINDOWS)):
        listing = {e.name: e for e in _list(dev, base).result.entries}
        assert listing["escape"].kind.value == "symlink" and listing["escape"].link_target
        blocked = _list(dev, base, ["escape"])
        assert blocked.status == Status.ERROR and blocked.error.code == ErrorCode.INVALID_INPUT
        assert blocked.result.blocked_code == "outside" and not blocked.result.entries
        assert "clave.txt" not in str(blocked.result)
        inside = _list(dev, base, ["interno"])
        assert inside.status == Status.OK  # un enlace que queda dentro del espacio sí se permite


def test_explorer_rejects_relative_paths_before_sending_anything(lab, student_dirs) -> None:
    for rel in (["..", "x"], ["../etc"], ["a/b"], ["C:"], [".", "a"], ["con"], ["x" * 101], ["a"] * 7, ["a\x00b"]):
        res = _list(PI1, REMOTE_BASE_LINUX, rel)
        assert res.status == Status.ERROR and res.executed is False, rel
        assert res.error.code == ErrorCode.INVALID_INPUT


def test_explorer_reports_missing_folder_and_missing_root(lab, student_dirs) -> None:
    missing = _list(PI1, REMOTE_BASE_LINUX, ["noexiste"])
    assert missing.result.blocked_code == "not-found" and missing.status == Status.ERROR
    nobody = FileExplorerService.list_remote(PI1, "Nadie9", REMOTE_BASE_LINUX, [])
    assert nobody.result.blocked_code == "no-root"
    not_dir = _list(PI1, REMOTE_BASE_LINUX, ["identificacion.txt"])
    assert not_dir.result.blocked_code == "not-dir"


def test_explorer_requires_session(lab) -> None:
    ghost = Device(id="nadie", name="nadie", ip="127.0.0.1", port=2299, os_kind=OSKind.LINUX)
    res = FileExplorerService.list_remote(ghost, "JSanchez", REMOTE_BASE_LINUX, [])
    assert res.error.code == ErrorCode.NO_SESSION and res.executed is False
