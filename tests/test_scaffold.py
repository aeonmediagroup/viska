from viska import APP_ID, __version__
from viska.app import main


def test_version_is_set() -> None:
    assert __version__


def test_app_id_is_reverse_dns() -> None:
    assert APP_ID == "se.idealvision.viska"


def test_main_returns_zero(capsys) -> None:
    assert main() == 0
    assert "Viska" in capsys.readouterr().out
