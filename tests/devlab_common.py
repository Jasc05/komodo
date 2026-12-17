"""Piezas compartidas por las pruebas de extremo a extremo contra dev_lab (acciones 26 a 32)."""

from __future__ import annotations

import shutil
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest

from komodo.config.constants import REMOTE_BASE_LINUX, REMOTE_BASE_WINDOWS
from komodo.config.paths import set_custom_data_dir
from komodo.core.models import Credentials, Device, OSKind, StudentIdentity
from komodo.core.results import ErrorCode, Status
from komodo.services.file_ops_service import FileOpsService
from komodo.services.folder_service import FolderService
from komodo.services.host_keys import HostKeyManager
from komodo.services.session_manager import SessionManager
from tools.dev_lab.server import DEV_PASSWORD, SANDBOX_DIR, DevLabManager

WIN = Device(id="bossgame", name="bossgame", ip="127.0.0.1", port=2201, os_kind=OSKind.WINDOWS, protocol="ssh")
PI1 = Device(id="raspi01", name="raspi01", ip="127.0.0.1", port=2202, os_kind=OSKind.LINUX)
PI2 = Device(id="raspi02", name="raspi02", ip="127.0.0.1", port=2203, os_kind=OSKind.LINUX)
PI3 = Device(id="raspi03", name="raspi03", ip="127.0.0.1", port=2204, os_kind=OSKind.LINUX)
ID = StudentIdentity("Javier Sánchez", "2GS231", "JSanchez", True, "S-26-32")
BASES = {"raspi01": REMOTE_BASE_LINUX, "raspi02": REMOTE_BASE_LINUX, "raspi03": REMOTE_BASE_LINUX,
         "bossgame": REMOTE_BASE_WINDOWS}
BOTH = pytest.mark.parametrize("dev", [PI1, WIN], ids=["linux", "windows"])


def connect(dev: Device) -> None:
    creds = Credentials("adminlab", DEV_PASSWORD)
    res = SessionManager.instance().connect(dev, creds, timeout=3.0)
    if res.error and res.error.code == ErrorCode.HOST_KEY_UNKNOWN:
        HostKeyManager.save_host_key(res.result["host"], res.result["key"])
        res = SessionManager.instance().connect(dev, creds, timeout=3.0)
    assert res.status == Status.OK, res.error


def sandbox(target: str) -> Path:
    """Carpeta real del estudiante en el sandbox de dev_lab."""
    base = SANDBOX_DIR / target
    return (base if base.exists() else Path(tempfile.gettempdir()) / "komodo_sandbox" / target) / "JSanchez"


def start_lab(tmp_path_factory: pytest.TempPathFactory, devices: list[Device]) -> DevLabManager:
    set_custom_data_dir(tmp_path_factory.mktemp("devlab_26_32"))
    manager = DevLabManager()
    manager.start()
    time.sleep(0.5)
    for dev in devices:
        connect(dev)
        assert FolderService.prepare_remote_device(dev, ID).status == Status.OK
    return manager


def stop_lab(manager: DevLabManager) -> None:
    SessionManager.instance().disconnect_all()
    manager.stop()


class Space:
    """Subcarpetas de prueba con nombre único que se borran al terminar."""

    def __init__(self) -> None:
        self.made: list[Path] = []

    def make(self, dev: Device) -> tuple[str, Path]:
        name = f"t{uuid.uuid4().hex[:8]}"
        res = FileOpsService.create_folder(dev, "JSanchez", BASES[dev.id], [], name)
        assert res.status == Status.OK, res.error
        path = sandbox(dev.id) / name
        self.made.append(path)
        return name, path

    def cleanup(self) -> None:
        for path in self.made:
            shutil.rmtree(path, ignore_errors=True)


def populate(folder: Path, files: dict[str, bytes]) -> None:
    for rel, data in files.items():
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def clear_folder(folder: Callable[[], Path] | Path) -> None:
    path = folder() if callable(folder) else folder
    if path.exists():
        for child in path.iterdir():
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
