from PySide6.QtDBus import QDBusMessage

from viska.core.filechooser import NativeAudioFileChooser, _folder_path


def portal_response(response: int, results: dict) -> QDBusMessage:
    message = QDBusMessage.createSignal(
        "/org/freedesktop/portal/desktop/request/viska/test",
        "org.freedesktop.portal.Request",
        "Response",
    )
    message.setArguments([response, results])
    return message


def test_portal_response_emits_selected_uri(qapp) -> None:
    chooser = NativeAudioFileChooser()
    selected: list[str] = []
    chooser.fileSelected.connect(selected.append)

    chooser.onResponse(portal_response(0, {"uris": ["file:///tmp/interview.ogg"]}))

    assert selected == ["file:///tmp/interview.ogg"]


def test_portal_cancel_does_not_emit(qapp) -> None:
    chooser = NativeAudioFileChooser()
    selected: list[str] = []
    chooser.fileSelected.connect(selected.append)

    chooser.onResponse(portal_response(1, {"uris": ["file:///tmp/interview.ogg"]}))

    assert selected == []


def test_folder_path_accepts_file_urls() -> None:
    assert _folder_path("file:///tmp").startswith("/tmp")
