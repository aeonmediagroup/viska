from viska import APP_ID, __version__


def test_version_is_set() -> None:
    assert __version__


def test_app_id_is_reverse_dns() -> None:
    assert APP_ID == "se.idealvision.viska"
