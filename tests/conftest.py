"""The tests give the engine a library of their own or none. One that is installed on the device must not join in."""

import pytest

from amv_bitnet.engine import BitNetEngine


@pytest.fixture(autouse=True)
def no_installed_library(request, monkeypatch):
    if "live" not in request.module.__name__:
        monkeypatch.setattr(BitNetEngine, "_find_library_path", lambda self: None)
