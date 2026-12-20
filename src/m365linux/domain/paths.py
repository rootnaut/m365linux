"""MOD-PATHS — application paths and the shared wipe list (FN-PATHS-01…02, D-063).

Standard library only: MOD-BOOT imports this module before Qt is loaded.
"""

from __future__ import annotations

import os.path
from collections.abc import Mapping

from m365linux.domain.types import AppPaths


def _xdg(env: Mapping[str, str], name: str, default: str) -> str:
    v = env.get(name, "")
    return os.path.normpath(v) if v and os.path.isabs(v) else default


def app_paths(env: Mapping[str, str], app_id: str = "m365linux") -> AppPaths:
    """FN-PATHS-01."""
    home = env.get("HOME", "")
    if not home or not os.path.isabs(home):
        raise ValueError("home_missing_or_relative")
    home = os.path.normpath(home)
    data = os.path.join(_xdg(env, "XDG_DATA_HOME", os.path.join(home, ".local", "share")), app_id)
    config = os.path.join(_xdg(env, "XDG_CONFIG_HOME", os.path.join(home, ".config")), app_id)
    cache = os.path.join(_xdg(env, "XDG_CACHE_HOME", os.path.join(home, ".cache")), app_id)
    state = os.path.join(_xdg(env, "XDG_STATE_HOME", os.path.join(home, ".local", "state")), app_id)
    rt = env.get("XDG_RUNTIME_DIR", "")
    runtime = os.path.join(os.path.normpath(rt), app_id) if rt and os.path.isabs(rt) else os.path.join(state, "run")
    return AppPaths(
        data=data,
        config=config,
        cache=cache,
        state=state,
        runtime=runtime,
        profile=os.path.join(data, "profile"),
        staging=os.path.join(cache, "staging"),
        settings_file=os.path.join(config, "settings.ini"),
        profile_state_file=os.path.join(data, "profile-state.ini"),
        audit_dir=os.path.join(state, "audit"),
        crash_dir=os.path.join(state, "crash"),
        wipe_marker=os.path.join(state, "wipe-pending"),
        lock_file=os.path.join(runtime, "instance.lock"),
        link_socket=os.path.join(runtime, "links.sock"),
        codec_file=os.path.join(data, "openh264", "libopenh264.so.7"),
    )


def wipe_list(paths: AppPaths) -> tuple[str, ...]:
    """FN-PATHS-02: what sign-out deletes. Never settings, audit, crash records, marker or lock."""
    return (paths.profile, paths.cache, paths.profile_state_file)
