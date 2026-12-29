import pytest

from switchon import logs


def test_tail(tmp_path):
    log = tmp_path / "shop.log"
    log.write_bytes(b"ready\nUse another port? \x1b[3")
    tail = logs.Tail(log)
    assert tail.read() == "ready\n"
    with log.open("ab") as file:
        file.write(b"2m(y/n) ")
    assert tail.read() == ""  # the line may not be complete yet
    assert tail.read() == "Use another port? (y/n) "

    log.write_bytes(b"again\n")
    assert tail.read() == "again\n"


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("\x1b[1;32mready\x1b[0m in 5 ms", "ready in 5 ms"),
        ("\x1b]0;title\x07a\x1b[2J\x00b", "ab"),
        ("one\r\ntwo\n", "one\ntwo\n"),
        ("10%\r20%\r\n", "20%\n"),
        ("diseño [x] 日本", "diseño [x] 日本"),
    ],
)
def test_clean(raw, shown):
    assert logs.clean(raw) == shown
