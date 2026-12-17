import gc

import pytest


@pytest.fixture(autouse=True)
def _limpiar_objetos_qt():
    """Antes de cada prueba se liberan los objetos Qt huérfanos de pruebas anteriores."""
    yield
    gc.collect()
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is not None:
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
