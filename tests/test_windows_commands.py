"""Los comandos de Windows deben caber en el límite de línea de cmd.exe (8191 caracteres)."""

from __future__ import annotations

from komodo.adapters.windows import MAX_COMMAND_CHARS, WindowsAdapter, ps_command
from komodo.config.constants import STUDENT_SUBFOLDERS


class _Runner:
    def __init__(self) -> None:
        self.commands: list[str] = []

    def run(self, cmd: str, timeout: float = 0):
        self.commands.append(cmd)

        class _Res:
            stdout = ""
            stderr = ""
            exit_code = 0

        return _Res()


def test_folder_prep_command_fits_cmd_limit_even_with_long_identity() -> None:
    adapter = WindowsAdapter.__new__(WindowsAdapter)
    adapter.runner = _Runner()
    adapter.prepare_student_folder(
        "C:\\Laboratorio", "JSanchez", "Nombre: " + "x" * 600 + "\n", list(STUDENT_SUBFOLDERS)
    )
    assert len(adapter.runner.commands[0]) < MAX_COMMAND_CHARS


def test_ps_command_has_no_unencoded_script_text() -> None:
    cmd = ps_command("Write-Output 'hola \"mundo\" & calc'")
    assert "calc" not in cmd and "&" not in cmd.split("-EncodedCommand ")[1]
