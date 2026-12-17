"""Script para preparar y optimizar los recursos gráficos de KOMODO.

Usa únicamente PySide6 (QImage/QPixmap) sin dependencias adicionales como Pillow.
Genera los iconos en distintos tamaños, recorta el emblema del logo y genera los
iconos SVG vectoriales necesarios.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

# Configurar Qt en modo offscreen para procesar imágenes sin entorno gráfico
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter


def ensure_dirs(base_dir: Path) -> tuple[Path, Path, Path]:
    """Crea los directorios de destino para los recursos."""
    assets_dir = base_dir / "komodo" / "assets"
    logo_dir = assets_dir / "logo"
    icons_dir = assets_dir / "icons"

    logo_dir.mkdir(parents=True, exist_ok=True)
    icons_dir.mkdir(parents=True, exist_ok=True)

    return assets_dir, logo_dir, icons_dir


def copy_source_assets(root_dir: Path, assets_dir: Path, logo_dir: Path) -> None:
    """Copia el logo original y el archivo .ico a las carpetas de recursos."""
    src_logo = root_dir / "komodo-logo.png"
    src_ico = root_dir / "komodo.ico"

    if src_logo.exists():
        shutil.copy2(src_logo, logo_dir / "komodo-logo.png")
        print(f"Copiado: {src_logo.name} -> {logo_dir}")

    if src_ico.exists():
        shutil.copy2(src_ico, assets_dir / "komodo.ico")
        print(f"Copiado: {src_ico.name} -> {assets_dir}")


def generate_emblem_sizes(root_dir: Path, logo_dir: Path) -> None:
    """Recorta el emblema del dragón (sin el texto) y genera varios tamaños."""
    src_logo = root_dir / "komodo-logo.png"
    if not src_logo.exists():
        print(f"Aviso: No se encontró {src_logo}")
        return

    img = QImage(str(src_logo))
    if img.isNull():
        print("Error: No se pudo cargar la imagen del logo")
        return

    # Dimensiones estimadas del emblema (sin el texto KOMODO inferior)
    # Dimensiones originales 643 x 640
    crop_x = 8
    crop_y = 15
    crop_w = min(627, img.width() - crop_x)
    crop_h = min(475, img.height() - crop_y)

    crop_rect = QRect(crop_x, crop_y, crop_w, crop_h)
    emblem_img = img.copy(crop_rect)

    # Hacer el recorte cuadrado para que no se deforme al escalar
    max_dim = max(emblem_img.width(), emblem_img.height())
    square_img = QImage(max_dim, max_dim, QImage.Format.Format_ARGB32_Premultiplied)
    square_img.fill(Qt.GlobalColor.transparent)

    painter = QPainter(square_img)
    offset_x = (max_dim - emblem_img.width()) // 2
    offset_y = (max_dim - emblem_img.height()) // 2
    painter.drawImage(offset_x, offset_y, emblem_img)
    painter.end()

    # Guardar en diferentes resoluciones estándar
    sizes = [32, 48, 64, 128, 256]
    for size in sizes:
        scaled = square_img.scaled(
            size,
            size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        dest_path = logo_dir / f"komodo-emblem-{size}.png"
        scaled.save(str(dest_path), "PNG")
        print(f"Generado: {dest_path.name}")


def generate_svg_icons(icons_dir: Path) -> None:
    """Genera iconos vectoriales genéricos en SVG (sin marcas registradas)."""
    # Icono de Windows (cuatro paneles limpios)
    windows_svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <rect x="3" y="3" width="8" height="8" rx="1"/>
  <rect x="13" y="3" width="8" height="8" rx="1"/>
  <rect x="3" y="13" width="8" height="8" rx="1"/>
  <rect x="13" y="13" width="8" height="8" rx="1"/>
</svg>"""

    # Icono de Linux (símbolo de terminal >_)
    linux_svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <rect x="2" y="3" width="20" height="18" rx="3"/>
  <path d="M7 8l4 4-4 4"/>
  <line x1="13" y1="16" x2="17" y2="16"/>
</svg>"""

    # Icono de servidor / host de red
    server_svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <rect x="2" y="2" width="20" height="8" rx="2"/>
  <rect x="2" y="14" width="20" height="8" rx="2"/>
  <line x1="6" y1="6" x2="6.01" y2="6"/>
  <line x1="6" y1="18" x2="6.01" y2="18"/>
</svg>"""

    (icons_dir / "windows.svg").write_text(windows_svg, encoding="utf-8")
    (icons_dir / "linux.svg").write_text(linux_svg, encoding="utf-8")
    (icons_dir / "server.svg").write_text(server_svg, encoding="utf-8")
    print("Iconos SVG generados correctamente.")


def main() -> None:
    _app = QGuiApplication(sys.argv)  # necesario para usar QPixmap/QImage
    root_dir = Path(__file__).resolve().parent.parent
    assets_dir, logo_dir, icons_dir = ensure_dirs(root_dir)

    copy_source_assets(root_dir, assets_dir, logo_dir)
    generate_emblem_sizes(root_dir, logo_dir)
    generate_svg_icons(icons_dir)
    print("Preparación de recursos completada con éxito.")


if __name__ == "__main__":
    main()
