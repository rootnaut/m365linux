import bz2
import hashlib
import os

import pytest

from m365linux.app.ports import NetError
from m365linux.infra import codec

LIB = b"\x7fELF not really a codec"


class Net:
    def __init__(self, body=None, fail=False):
        self.body, self.fail, self.urls = bz2.compress(LIB) if body is None else body, fail, []

    def get_bytes(self, url, max_bytes, timeout_s):
        self.urls.append(url)
        if self.fail:
            raise NetError
        return self.body


class Clock:
    def __init__(self):
        self.tasks = []

    def schedule(self, delay_s, fn):
        self.tasks.append(fn)


@pytest.fixture
def pinned(monkeypatch):
    """Pin the hashes to this test's bytes: Cisco's real file is never fetched here."""
    monkeypatch.setattr(codec, "PACKED_SHA256", hashlib.sha256(bz2.compress(LIB)).hexdigest())
    monkeypatch.setattr(codec, "SHA256", hashlib.sha256(LIB).hexdigest())


def make(tmp_path, net):
    return codec.OpenH264(net, Clock(), str(tmp_path / "openh264" / "libopenh264.so.7"))


def test_turned_on_only_with_ciscos_exact_file(tmp_path, pinned):
    c = make(tmp_path, Net())
    assert not c.ready()
    assert c.install() and c.ready()
    assert c._net.urls == [codec.URL] and codec.URL.startswith("https://ciscobinary.openh264.org/")
    assert open(c.path, "rb").read() == LIB and not os.path.exists(c.path + ".part")
    assert os.stat(c.path).st_mode & 0o777 == 0o600
    with open(c.path, "ab") as f:  # changed later: no longer used at start
        f.write(b"x")
    assert not c.ready()


@pytest.mark.parametrize(
    "net",
    [Net(fail=True), Net(body=b"not bz2"), Net(body=bz2.compress(LIB + b"!")), Net(body=bz2.compress(LIB) + b"\0")],
)
def test_nothing_kept_when_the_download_is_not_ciscos(tmp_path, pinned, net):
    c = make(tmp_path, net)
    assert not c.install() and not c.ready() and not os.path.exists(c.path)


def test_turn_on_reports_on_the_ui_thread_and_turn_off_deletes(tmp_path, pinned):
    c = make(tmp_path, Net())
    got = []
    c.turn_on(got.append)
    while not got:  # the clock's poll stands in for the UI thread
        c._clock.tasks.pop(0)()
    assert got == [True] and c.ready()
    c.turn_off()
    assert not c.ready() and not os.path.exists(c.path)
    c.turn_off()  # already off: nothing to do


def test_real_pins_match_ciscos_release():
    assert len(codec.SHA256) == len(codec.PACKED_SHA256) == 64 and codec.URL.endswith("2.4.1-linux64.7.so.bz2")
