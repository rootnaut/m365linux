"""MOD-MSG — all user-facing texts (FN-MSG-01…02). Message rule: 01-requirements §1.5."""

from __future__ import annotations

import re
import string
from collections.abc import Sequence

from m365linux.domain.types import MessageKey, UnknownMessage, UserMessage
from m365linux.domain.url import strip_controls

# key: (title, what, why, action, help anchor)
_T: dict[MessageKey, tuple[str, str, str, str, str | None]] = {
    MessageKey.BLOCKED_LINK: (
        "Page blocked",
        "A page tried to open inside the app and was stopped.",
        "Only Microsoft 365 pages may open inside this app, and only when you click a link.",
        "If you expected this page, click the link again or open it in your web browser.",
        "links",
    ),
    MessageKey.OFFLINE: (
        "No connection",
        "$service could not be loaded.",
        "Your computer seems to be offline, or Microsoft 365 cannot be reached.",
        "Check your network connection, then press Retry.",
        None,
    ),
    MessageKey.SANDBOX_MISSING: (
        "Security protection missing",
        "The app will not start.",
        "The web engine's protection (sandbox) is not active on this system.",
        "Run the system check and follow the setup guide to enable the sandbox.",
        "sandbox",
    ),
    MessageKey.SCREENSHARE_UNAVAILABLE: (
        "Screen sharing not available",
        "Your screen cannot be shared from this app.",
        "Screen sharing currently works only in an X11 desktop session.",
        "Log in with an X11 session to share your screen, or share from a web browser.",
        "screen-sharing",
    ),
    MessageKey.KEY_UNREACHABLE: (
        "Security key not found",
        "The app cannot talk to your security key.",
        "The key is not plugged in, or your system does not allow access to it.",
        "Plug in the key and try again. If it keeps failing, run the system check.",
        "security-key",
    ),
    MessageKey.PIN_WRONG: (
        "Wrong PIN",
        "The security key PIN was not accepted.",
        "The PIN you entered does not match. $remaining attempts are left.",
        "Enter the PIN again carefully.",
        "security-key",
    ),
    MessageKey.PIN_BLOCKED: (
        "Security key locked",
        "Your security key is locked.",
        "The PIN was entered wrongly too many times.",
        "Remove and re-insert the key. If it stays locked, reset it with the maker's tool and register it again.",
        "security-key",
    ),
    MessageKey.KEY_TIMEOUT: (
        "Security key timed out",
        "Sign-in with the security key did not finish.",
        "The key was not touched in time.",
        "Try again and touch the key when it blinks.",
        "security-key",
    ),
    MessageKey.KEY_NOT_REGISTERED: (
        "Security key not registered",
        "This security key cannot sign you in.",
        "The key is not registered for this account.",
        "Register the key in your Microsoft account security settings, or use another sign-in method.",
        "security-key",
    ),
    MessageKey.WIPE_FAILED: (
        "Could not delete local data",
        "Your local sign-in data could not be deleted.",
        "Some files could not be removed.",
        "Close other programs that may use the app's files and start the app again.",
        "sign-out",
    ),
    MessageKey.WIPE_NOT_DONE: (
        "Sign-out stopped",
        "Your local data was NOT deleted.",
        "The app could not prepare the deletion of your local data.",
        "Make sure your disk is not full, then try signing out again or quit the app.",
        "sign-out",
    ),
    MessageKey.SIGNOUT_SERVER_FAILED: (
        "Microsoft sign-out not confirmed",
        "Microsoft did not confirm the sign-out.",
        "The connection failed or took too long. Your local data is still deleted.",
        "To be sure, sign out of other devices from your Microsoft account page.",
        "sign-out",
    ),
    MessageKey.DANGEROUS_FILE: (
        "Possibly dangerous file",
        "The file $name can run programs on your computer.",
        "Files of this type can harm your computer if they come from someone you don't trust.",
        "Save it only if you trust the sender. The app will never open or run it.",
        "downloads",
    ),
    MessageKey.CERT_ERROR: (
        "Secure connection failed",
        "A page from $host was blocked.",
        "Its security certificate is not valid, so the connection may not be private.",
        "Try again later. If it keeps happening, your network may be interfering.",
        None,
    ),
    MessageKey.ORG_CONFIRM: (
        "Confirm your organisation",
        "OneDrive and SharePoint will open pages of $site.",
        "The app only opens files from your own organisation.",
        "Choose Confirm if this is your organisation's address, otherwise choose Cancel.",
        "organisation",
    ),
    MessageKey.ORG_NOT_FOUND: (
        "Organisation not found",
        "OneDrive and SharePoint are not available yet.",
        "The app could not find your organisation's address.",
        "Sign in first, then choose Retry in the OneDrive or SharePoint view.",
        "organisation",
    ),
    MessageKey.LINK_NOT_DOWNLOADED: (
        "Download did not start",
        "The file behind the link was not downloaded.",
        "SharePoint did not send it within a minute.",
        "Click the link to open the file, and download it from there.",
        "downloads",
    ),
    MessageKey.DOWNLOAD_NEEDS_ORG: (
        "Organisation not known yet",
        "Files of your organisation cannot be downloaded yet.",
        "The app does not know your organisation's SharePoint addresses.",
        'In Settings, turn on "Open Word, Excel and PowerPoint links inside the app", then try again.',
        "organisation",
    ),
    MessageKey.UPDATE_AVAILABLE: (
        "Update available",
        "Version $version of the app is available.",
        "Newer versions contain security fixes.",
        "Install the update from your package manager or the project's release page.",
        "updates",
    ),
    MessageKey.CRASH_REPORT: (
        "The app closed unexpectedly",
        "The app stopped working last time.",
        "An internal error happened. A cleaned report was saved on this computer.",
        "You can review the report and choose to send it, or ignore it.",
        "crash-reports",
    ),
    MessageKey.BROWSER_FAILED: (
        "Could not open your browser",
        "The link could not be opened in your web browser.",
        "No default web browser was found.",
        "Set a default web browser in your system settings and try again.",
        None,
    ),
    MessageKey.DOWNLOAD_FAILED: (
        "Download not saved",
        "The file $name was not saved.",
        "The download failed or the folder could not be written.",
        "Choose another folder and download the file again.",
        "downloads",
    ),
    MessageKey.STARTUP_FAILED: (
        "The app could not start",
        "The app stopped during start-up.",
        "A required check failed: $check.",
        "Run the system check and follow the setup guide.",
        "system-check",
    ),
    MessageKey.SAVE_FAILED: (
        "Change not saved",
        "Your change to $what works now but was not saved.",
        "The app could not write its settings file.",
        "Make sure your disk is not full, then make the change again. Otherwise it is undone after a restart.",
        "settings",
    ),
    MessageKey.SIGNOUT_RESTART_FAILED: (
        "Sign-out not finished",
        "The app could not restart itself to finish signing out.",
        "Restarting is the step that deletes your local data.",
        "Quit the app and start it again. Your local data is deleted before anything loads.",
        "sign-out",
    ),
    MessageKey.SCALE_CHANGED: (
        "Display scaling changed",
        "The mouse pointer may look too big or too small in this app.",
        "The app sets the pointer size when it starts, and your display scaling changed since then.",
        "Restart the app to fix it.",
        None,
    ),
    MessageKey.SNAP_ACCESS_OFF: (  # short on purpose; the terminal command is in --check and the README
        "Allow access to your $devices",
        "Access is turned off.",
        "Snap apps need your permission first.",
        "In Settings › Apps › M365 Linux, turn on $switches, then restart the app.",
        "snap",
    ),
}

# The snap's plugs the store does not connect by itself (ADR-0019), by the name people know them by, and by the label
# of their switch in GNOME Settings › Apps (snapd-glib's snapd_interface_make_label) [Verified 2026-12-21, GNOME 46].
SNAP_ACCESS = {"camera": "camera", "audio-record": "microphone", "u2f-devices": "security keys"}
SNAP_SWITCH = {
    "camera": "Use your camera",
    "audio-record": "Record audio",
    "u2f-devices": "Read/write access to U2F devices exposed",
}


def snap_command(plugs: Sequence[str]) -> str:
    return " && ".join(f"sudo snap connect m365linux:{p}" for p in plugs)


def snap_access_message(plugs: Sequence[str]) -> UserMessage:
    return message(
        MessageKey.SNAP_ACCESS_OFF,
        devices=" and ".join(SNAP_ACCESS[p] for p in plugs),
        switches=" and ".join(f"“{SNAP_SWITCH[p]}”" for p in plugs),
    )


def message(key: MessageKey, **params: str) -> UserMessage:
    """FN-MSG-01."""
    if key not in _T:
        raise UnknownMessage
    clean = {k: strip_controls(str(v))[:200] for k, v in params.items()}
    title, what, why, action, anchor = _T[key]
    try:
        parts = [string.Template(t).substitute(clean) for t in (title, what, why, action)]
    except KeyError as e:
        raise ValueError("missing_parameter") from e
    return UserMessage(parts[0], parts[1], parts[2], parts[3], anchor)


_FORBIDDEN = re.compile(r"https?://|www\.|Traceback|Error code|0x[0-9a-fA-F]+|\bE\d{3,}\b")


def check_message_rule(
    templates: dict[MessageKey, tuple[str, str, str, str, str | None]] | None = None,
) -> list[str]:
    """FN-MSG-02: every message has what/why/action, and no addresses, codes or trace markers."""
    out = []
    t = _T if templates is None else templates
    for k in MessageKey:
        if k not in t:
            out.append(f"{k.name}: missing")
            continue
        title, what, why, action, _ = t[k]
        if not (title and what and why and action):
            out.append(f"{k.name}: needs title/what/why/action")
        if any(_FORBIDDEN.search(x) for x in (title, what, why, action)):
            out.append(f"{k.name}: contains an address, code or trace marker")
    return out
