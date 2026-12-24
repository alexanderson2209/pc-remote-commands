import threading
import time

import pytest

import copy_to_clipboard as clip


@pytest.mark.parametrize(
    "text,expected",
    [
        ("", "0 characters"),
        ("a", "1 character"),
        ("ab", "2 characters"),
        ("x" * 1234567, "1,234,567 characters"),
    ],
)
def test_describe(text, expected):
    assert clip._describe(text) == expected


def test_notifications_never_reveal_the_text(fake_clipboard):
    secret = "hunter2"
    fake_clipboard.read.return_value = secret
    clip.copy_to_clipboard(secret)
    assert clip.retrieve_from_clipboard() == secret
    assert fake_clipboard.notify.call_count == 2
    for call in fake_clipboard.notify.call_args_list:
        assert secret not in str(call)
        assert "7 characters" in call.kwargs["message"]


def test_no_notification_when_the_clipboard_fails(fake_clipboard):
    fake_clipboard.write.side_effect = RuntimeError
    with pytest.raises(RuntimeError):
        clip.copy_to_clipboard("x")
    fake_clipboard.notify.assert_not_called()
    assert not clip._clipboard_lock.locked()


def test_only_one_thread_uses_the_clipboard_at_a_time(fake_clipboard):
    active, most = 0, 0

    def use(*_):
        nonlocal active, most
        active += 1
        most = max(most, active)
        time.sleep(0.02)
        active -= 1
        return ""

    fake_clipboard.write.side_effect = use
    fake_clipboard.read.side_effect = use
    threads = [
        threading.Thread(target=target, args=args)
        for target, args in [
            (clip.copy_to_clipboard, ("x",)),
            (clip.retrieve_from_clipboard, ()),
        ]
        * 4
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert fake_clipboard.write.call_count == 4
    assert most == 1
