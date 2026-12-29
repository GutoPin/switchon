import pytest

from switchon import logs


@pytest.fixture
def log(tmp_path):
    return tmp_path / "shop.log"


def add(log, data: bytes):
    with log.open("ab") as file:
        file.write(data)


def test_only_what_is_new(log):
    add(log, b"one\n")
    tail = logs.Tail(log)
    assert tail.read() == "one\n"
    assert tail.read() == ""
    add(log, b"two\n")
    assert tail.read() == "two\n"


def test_a_line_without_an_end_waits_until_nothing_more_comes(log):
    add(log, b"ready\nPort in use, use another? \x1b[3")
    tail = logs.Tail(log)
    assert tail.read() == "ready\n"
    add(log, "2m(Y/n) ñ".encode()[:-1])
    assert tail.read() == ""
    assert tail.read() == "Port in use, use another? (Y/n) "


def test_a_line_shown_early_and_then_written_again(log):
    add(log, b"wait 1")
    tail = logs.Tail(log)
    assert (tail.read(), tail.read()) == ("", "wait 1")
    add(log, b"\rwait 2\ndone\n")
    assert tail.read() == "\nwait 2\ndone\n"


def test_a_long_log_starts_near_its_end(log):
    add(log, b"x" * 99 + b"\n")
    for _ in range(4):
        log.write_bytes(log.read_bytes() * 10)
    add(log, b"last\n")
    text = logs.Tail(log).read()
    assert text.endswith("last\n")
    assert len(text) <= logs.LIMIT
    assert set(text.splitlines()[:-1]) == {"x" * 99}


def test_a_log_that_starts_again(log):
    add(log, b"a long first run\n")
    tail = logs.Tail(log)
    tail.read()
    log.write_bytes(b"second\n")
    assert tail.read() == "second\n"


def test_a_log_that_does_not_exist(log):
    assert logs.Tail(log).read() == ""


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("\x1b[1;32mready\x1b[0m in 5 ms", "ready in 5 ms"),
        ("\x1b[2J\x1b[H\x1bcready", "ready"),
        ("\x1b]0;title\x07a\x1b]8;;http://x\x1b\\b", "ab"),
        ("one\r\ntwo\n", "one\ntwo\n"),
        ("10%\r20%\r\n", "20%\n"),
        ("10%\r20%", "20%"),
        ("\x1b[2K\x1b[1G- wait\x1b[2K\x1b[Gdone\n", "done\n"),
        ("one\n\n\n\n\ntwo\n", "one\n\ntwo\n"),
        ("a\x07\x00\x9bb\tc", "ab\tc"),
        ("diseño ● 日本", "diseño ● 日本"),
        ("arr[0] = [x]", "arr[0] = [x]"),
    ],
)
def test_control_codes_never_reach_the_screen(raw, shown):
    assert logs.clean(raw) == shown
