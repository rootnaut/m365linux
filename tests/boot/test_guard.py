import os
import stat

import pytest

from m365linux.boot import guard
from m365linux.domain.paths import app_paths


def test_root_refused():
    r = guard.run(["m365linux"], {"HOME": "/tmp"}, euid=0)
    assert r.refusal is guard.Refusal.ROOT


@pytest.mark.parametrize("argv,mode", [(["x"], guard.Mode.NORMAL), (["x", "--check"], guard.Mode.CHECK),
                                       (["x", "--version"], guard.Mode.VERSION), (["x", "--evil"], None),
                                       (["x", "--check", "--version"], None), (["x", "--remote-debugging-port=1"], None)])  # fmt: skip
def test_args(argv, mode):
    assert guard.parse_args(argv) is mode


def test_bad_args_refused():
    assert guard.run(["x", "--no-sandbox"], {"HOME": "/tmp"}, euid=1000).refusal is guard.Refusal.BAD_ARGS


def test_env_filter():
    env = {"HOME": "/h", "LC_ALL": "C", "XDG_RUNTIME_DIR": "/run/user/1", "LD_PRELOAD": "/x.so",
           "QTWEBENGINE_CHROMIUM_FLAGS": "--no-sandbox", "QTWEBENGINE_DISABLE_SANDBOX": "1",
           "PYTHONPATH": "/x", "QT_QPA_PLATFORM": "offscreen", "https_proxy": "http://p:3128", "bad name": "x"}  # fmt: skip
    kept, removed = guard.filter_environment(env)
    assert set(kept) == {"HOME", "LC_ALL", "XDG_RUNTIME_DIR", "https_proxy"}
    assert "LD_PRELOAD" in removed and "QT_QPA_PLATFORM" in removed and "<invalid-name>" in removed
    assert "/x.so" not in str(removed)


def test_snap_paths_kept_only_inside_the_snap(tmp_path):
    snap = tmp_path / "snap"
    (snap / "lib").mkdir(parents=True)
    code = snap / "lib" / "guard.py"
    code.touch()
    root = guard.snap_root({"SNAP": str(snap)}, str(code))
    assert root == os.path.realpath(snap)
    env = {
        "LD_LIBRARY_PATH": f":{snap}/lib::{snap}/usr/lib",  # empty entries = current folder: dropped
        "LIBGL_DRIVERS_PATH": f"{snap}/lib:/tmp/evil",  # one entry outside: whole variable removed
        "PYTHONPATH": "/home/x",
    }
    kept, removed = guard.filter_environment(env, root)
    assert kept == {"LD_LIBRARY_PATH": f"{snap}/lib:{snap}/usr/lib"}
    assert removed == ("LIBGL_DRIVERS_PATH", "PYTHONPATH")
    # A SNAP variable outside a real snap (this code is not under it) changes nothing.
    assert guard.snap_root({"SNAP": str(snap)}) is None
    assert guard.snap_root({"SNAP": "/"}, str(code)) is None
    assert guard.filter_environment(env)[0] == {}


def test_snap_cookie_kept_only_in_a_snap(tmp_path):
    """snapctl names the asking snap with SNAP_COOKIE: without it, 'is-connected' fails [Verified 2026-12-16]."""
    env = {"SNAP_COOKIE": "dGhlIGNvb2tpZQ", "HOME": "/h"}
    assert guard.filter_environment(env, str(tmp_path))[0]["SNAP_COOKIE"] == "dGhlIGNvb2tpZQ"
    assert "SNAP_COOKIE" in guard.filter_environment(env)[1]


def test_sound_server_kept_in_a_snap_only_as_the_users_own_socket(tmp_path):
    """The snap's runtime folder is its own, so the engine finds the desktop's sound server only by PULSE_SERVER:
    without it calls had no microphone, speaker or ringing (NotFoundError, 2026-12-19)."""
    uid = os.getuid()
    own = f"unix:/run/user/{uid}/snap.m365linux/../pulse/native"  # as the snap launcher sets it
    kept = guard.filter_environment({"PULSE_SERVER": own}, str(tmp_path))[0]
    assert kept == {"PULSE_SERVER": f"unix:/run/user/{uid}/pulse/native"}
    for bad in ("tcp:203.0.113.5:4713", f"unix:/run/user/{uid + 1}/pulse/native", "unix:/tmp/pulse/native",
                f"/run/user/{uid}/pulse/native", f"unix:/run/user/{uid}/pulse/native/../../x/pulse/native"):  # fmt: skip
        assert "PULSE_SERVER" in guard.filter_environment({"PULSE_SERVER": bad}, str(tmp_path))[1], bad
    assert "PULSE_SERVER" in guard.filter_environment({"PULSE_SERVER": own})[1]  # outside a snap the default works


def test_snapd_host_driver_folders_are_kept_in_a_snap(tmp_path):
    """The snap launcher puts snapd's host graphics-driver folders first; dropping the whole path left the engine's
    helper process without libGL.so.1 (crash at start, 2026-12-15). Only snapd's own root-owned folders count."""
    snap = tmp_path / "snap"
    (snap / "lib").mkdir(parents=True)
    root = os.path.realpath(snap)
    path = f"/var/lib/snapd/lib/gl:/var/lib/snapd/lib/gl32:{snap}/lib"
    assert guard.filter_environment({"LD_LIBRARY_PATH": path}, root)[0] == {"LD_LIBRARY_PATH": path}
    for bad in ("/var/lib/snapd/lib/gl/../../../../tmp", "/var/lib/snapd/lib", "/var/lib/snapd/lib/gl2"):
        assert guard.filter_environment({"LD_LIBRARY_PATH": f"{bad}:{snap}/lib"}, root)[0] == {}


def test_qpa_allowed_values():
    assert guard.filter_environment({"QT_QPA_PLATFORM": "wayland"})[0] == {"QT_QPA_PLATFORM": "wayland"}


def test_runtime_dir_safe(tmp_path):
    d = tmp_path / "rt"
    d.mkdir(mode=0o700)
    assert guard.runtime_dir_safe(str(d))
    os.chmod(d, 0o755)
    assert not guard.runtime_dir_safe(str(d))
    link = tmp_path / "link"
    link.symlink_to(d)
    assert not guard.runtime_dir_safe(str(link))
    assert not guard.runtime_dir_safe(str(tmp_path / "missing"))
    assert not guard.runtime_dir_safe(str(d), uid=os.getuid() + 1)


def env_for(tmp_path):
    rt = tmp_path / "run"
    rt.mkdir(mode=0o700, exist_ok=True)
    return {"HOME": str(tmp_path / "home"), "XDG_RUNTIME_DIR": str(rt)}


def test_full_run_creates_private_dirs(tmp_path):
    r = guard.run(["x"], env_for(tmp_path), euid=1000)
    try:
        assert r.refusal is None and r.wipe_status is guard.WipeStatus.NONE
        for d in (r.paths.profile, r.paths.staging, r.paths.audit_dir, r.paths.config):
            assert stat.S_IMODE(os.stat(d).st_mode) == 0o700
    finally:
        os.close(r.lock_fd)


def test_single_instance(tmp_path):
    env = env_for(tmp_path)
    r1 = guard.run(["x"], env, euid=1000)
    try:
        p = app_paths(env)
        assert guard.acquire_lock(p.lock_file, wait_s=0.2) is None
    finally:
        os.close(r1.lock_fd)
    fd = guard.acquire_lock(p.lock_file, wait_s=0.2)
    assert fd is not None
    os.close(fd)


def test_unsafe_runtime_dir_refused(tmp_path):
    env = env_for(tmp_path)
    os.chmod(env["XDG_RUNTIME_DIR"], 0o755)
    assert guard.run(["x"], env, euid=1000).refusal is guard.Refusal.BAD_RUNTIME_DIR


def test_no_home(tmp_path):
    assert guard.run(["x"], {}, euid=1000).refusal is guard.Refusal.NO_HOME


def test_pending_wipe(tmp_path):
    env = env_for(tmp_path)
    p = app_paths(env)
    r = guard.run(["x"], env, euid=1000)
    os.close(r.lock_fd)
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me")
    (open(os.path.join(p.profile, "Cookies"), "w")).write("secret")
    os.symlink(outside, os.path.join(p.profile, "link-to-outside"))
    os.makedirs(os.path.join(p.staging, "req-1"))
    open(p.profile_state_file, "w").write("{}")
    open(p.settings_file, "w").write("{}")
    os.makedirs(p.audit_dir, exist_ok=True)
    open(os.path.join(p.audit_dir, "audit.jsonl"), "w").write("{}")
    open(p.wipe_marker, "w").close()
    r = guard.run(["x"], env, euid=1000)
    try:
        assert r.wipe_status is guard.WipeStatus.DONE
        assert os.listdir(p.profile) == [] and not os.path.exists(p.profile_state_file)
        assert not os.path.exists(p.wipe_marker)
        assert outside.read_text() == "keep me"  # symlink target untouched
        assert os.path.exists(p.settings_file) and os.path.exists(os.path.join(p.audit_dir, "audit.jsonl"))
    finally:
        os.close(r.lock_fd)


def test_wipe_failure(tmp_path, monkeypatch):
    env = env_for(tmp_path)
    p = app_paths(env)
    r = guard.run(["x"], env, euid=1000)
    os.close(r.lock_fd)
    open(p.wipe_marker, "w").close()

    def boom(path):
        raise PermissionError

    monkeypatch.setattr(guard, "_remove", boom)
    r = guard.run(["x"], env, euid=1000)
    try:
        assert r.wipe_status is guard.WipeStatus.FAILED and os.path.exists(p.wipe_marker)
    finally:
        os.close(r.lock_fd)


def test_version_mode_does_nothing_else(tmp_path):
    r = guard.run(["x", "--version"], {}, euid=1000)
    assert r.mode is guard.Mode.VERSION and r.refusal is None and r.paths is None


# ---------------------------------------------------------------- D-085 one-time folder migration
class TestLegacyMigration:
    def env(self, tmp_path):
        return {"HOME": str(tmp_path)}

    def test_moves_old_folders_once(self, tmp_path):
        from m365linux.domain.paths import app_paths

        env = self.env(tmp_path)
        old = tmp_path / ".local" / "share" / "m365ws"
        (old / "profile").mkdir(parents=True)
        (old / "profile-state.ini").write_text("x")
        new = app_paths(env)
        moved = guard.migrate_legacy_dirs(env, new)
        assert moved == (new.data,) and (tmp_path / ".local/share/m365linux/profile-state.ini").read_text() == "x"
        assert not old.exists() and guard.migrate_legacy_dirs(env, new) == ()

    def test_never_overwrites_new_folder(self, tmp_path):
        from m365linux.domain.paths import app_paths

        env = self.env(tmp_path)
        (tmp_path / ".config" / "m365ws").mkdir(parents=True)
        (tmp_path / ".config" / "m365linux").mkdir(parents=True)
        assert guard.migrate_legacy_dirs(env, app_paths(env)) == ()
        assert (tmp_path / ".config" / "m365ws").exists()

    def test_symlink_and_foreign_owner_ignored(self, tmp_path):
        from m365linux.domain.paths import app_paths

        env = self.env(tmp_path)
        target = tmp_path / "elsewhere"
        target.mkdir()
        (tmp_path / ".cache").mkdir()
        os.symlink(target, tmp_path / ".cache" / "m365ws")
        (tmp_path / ".local" / "state" / "m365ws").mkdir(parents=True)
        moved = guard.migrate_legacy_dirs(env, app_paths(env), uid=os.getuid() + 1)
        assert moved == () and os.path.islink(tmp_path / ".cache" / "m365ws")


def test_trace_argument():
    assert guard.parse_args(["m365linux", "--trace"]) is guard.Mode.TRACE
    assert guard.parse_args(["m365linux", "--trace", "--check"]) is None


def test_leftover_download_folders_are_cleared_at_start(tmp_path):
    """Qt restarts download numbers at 1 each run, so staging/1 from last run broke the next download."""
    from m365linux.domain.paths import app_paths

    env = {"HOME": str(tmp_path), "XDG_RUNTIME_DIR": ""}
    paths = app_paths(env)
    os.makedirs(os.path.join(paths.staging, "1"))
    res = guard.run(["m365linux"], env, euid=os.getuid() or 1000)
    try:
        assert res.refusal is None and os.listdir(paths.staging) == []
    finally:
        if res.lock_fd is not None:
            os.close(res.lock_fd)


def test_second_launch_leaves_the_running_apps_downloads_alone(tmp_path):
    from m365linux.domain.paths import app_paths

    env = {"HOME": str(tmp_path), "XDG_RUNTIME_DIR": ""}
    first = guard.run(["m365linux"], env, euid=os.getuid() or 1000)
    try:
        in_progress = os.path.join(app_paths(env).staging, "1")
        os.makedirs(in_progress)
        second = guard.run(["m365linux"], env, euid=os.getuid() or 1000)
        assert second.refusal is guard.Refusal.ALREADY_RUNNING and os.path.isdir(in_progress)
    finally:
        if first.lock_fd is not None:
            os.close(first.lock_fd)


def test_one_teams_link_is_accepted_as_argument():
    link = "msteams:/l/meetup-join/19%3ameeting_abc%40thread.v2/0"
    assert (
        guard.parse_args(["m365linux", link]) is guard.Mode.NORMAL and guard.link_argument(["m365linux", link]) == link
    )
    for bad in ("msteams:/l/x --no-sandbox", "--no-sandbox", "file:///etc/passwd", "http://x/" + "a" * 3000):
        assert guard.link_argument(["m365linux", bad]) is None  # the core then rejects non-Teams https links
    assert guard.parse_args(["m365linux", link, "--trace"]) is None
