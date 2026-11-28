import pytest

from cyanide.persistence import atomic

from .helpers import make_pdf


@pytest.fixture
def pdf(tmp_path):
    return make_pdf(tmp_path / "paper.pdf")


@pytest.fixture
def home(tmp_path):
    """Isolated XDG data dir for fallback projects."""
    return tmp_path / "xdg"


@pytest.fixture(autouse=True)
def _no_fault():
    atomic.fault_hook = None
    yield
    atomic.fault_hook = None
