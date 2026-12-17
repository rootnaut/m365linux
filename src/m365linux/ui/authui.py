"""MOD-AUTHUI — security-key dialogs for the engine's WebAuthn requests (FN-AUTHUI-01).

Only UX: account choice, PIN entry, touch prompt, results. All WebAuthn logic stays in the engine;
nothing is intercepted (FR-F5-06). The PIN lives only in the line edit for one request and is cleared
right after it is handed to the engine; it is never logged (FR-F5-03). Any error → cancel the request.
[Unverified with a real key until SPIKE-001 round 2.]
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWebEngineCore import QWebEngineWebAuthUxRequest
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QVBoxLayout,
    QWidget,
)

from m365linux.domain.msg import message, snap_access_message
from m365linux.domain.types import MessageKey, UserMessage

log = logging.getLogger(__name__)

St = QWebEngineWebAuthUxRequest.WebAuthUxState
Fail = QWebEngineWebAuthUxRequest.RequestFailureReason
PinReason = QWebEngineWebAuthUxRequest.PinEntryReason
PinErr = QWebEngineWebAuthUxRequest.PinEntryError

_FAILURES = {
    Fail.Timeout: MessageKey.KEY_TIMEOUT,
    Fail.KeyNotRegistered: MessageKey.KEY_NOT_REGISTERED,
    Fail.HardPinBlock: MessageKey.PIN_BLOCKED,
    Fail.SoftPinBlock: MessageKey.PIN_BLOCKED,
    Fail.AuthenticatorRemovedDuringPinEntry: MessageKey.KEY_UNREACHABLE,
}


def failure_message(reason: QWebEngineWebAuthUxRequest.RequestFailureReason) -> UserMessage:
    key = _FAILURES.get(reason)
    if key is not None:
        return message(key)
    return UserMessage(
        "Security key sign-in failed",
        "Sign-in with your security key did not finish.",
        "The key or the request did not complete.",
        "Try again. If it keeps failing, run the system check.",
    )


class SecurityKeyDialog(QDialog):
    def __init__(self, req: QWebEngineWebAuthUxRequest, parent: QWidget | None, hint: UserMessage | None = None
                 ) -> None:  # fmt: skip
        super().__init__(parent)
        self._req = req
        # Access off in the snap (ADR-0019): asking to insert a key would not help, so say how to allow it.
        self._hint = f"{hint.title}\n\n{hint.what} {hint.why} {hint.action}" if hint else ""
        self._finished = False
        self._new_pin = False  # setting/changing a PIN needs it twice
        self.setWindowTitle(f"Security key — {req.relyingPartyId()}")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self._lay = QVBoxLayout(self)
        self._text = QLabel()
        self._text.setTextFormat(Qt.TextFormat.PlainText)
        self._text.setWordWrap(True)
        self._text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._accounts = QListWidget()
        self._pin = QLineEdit()
        self._pin2 = QLineEdit()
        for e, name in ((self._pin, "PIN"), (self._pin2, "New PIN again")):
            e.setEchoMode(QLineEdit.EchoMode.Password)
            e.setAccessibleName(name)
        self._buttons = QDialogButtonBox()
        self._ok = self._buttons.addButton("Continue", QDialogButtonBox.ButtonRole.AcceptRole)
        self._retry = self._buttons.addButton("Try again", QDialogButtonBox.ButtonRole.ActionRole)
        cancel = self._buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        # Enter in the PIN field (or on the account list) means Continue, never Cancel or Try again.
        self._ok.setDefault(True)
        for b in (self._retry, cancel):
            b.setAutoDefault(False)
        self._ok.clicked.connect(self._continue)
        self._retry.clicked.connect(self._do_retry)
        cancel.clicked.connect(self.reject)
        for w in (self._text, self._accounts, self._pin, self._pin2, self._buttons):
            self._lay.addWidget(w)
        req.stateChanged.connect(self._update)
        self._update(req.state())

    def _show(self, *, accounts: bool = False, pin: bool = False, pin2: bool = False, ok: bool = False,
              retry: bool = False) -> None:  # fmt: skip
        self._accounts.setVisible(accounts)
        self._pin.setVisible(pin)
        self._pin2.setVisible(pin2)
        self._ok.setVisible(ok)
        self._retry.setVisible(retry)

    def _update(self, state: QWebEngineWebAuthUxRequest.WebAuthUxState) -> None:
        try:
            if state is St.SelectAccount:
                self._accounts.clear()
                self._accounts.addItems(list(self._req.userNames()))
                self._accounts.setCurrentRow(0)
                self._text.setText("Choose the account to sign in with.")
                self._show(accounts=True, ok=True)
            elif state is St.CollectPin:
                self._collect_pin()
            elif state is St.FinishTokenCollection:
                self._text.setText("Touch your security key now.")
                self._show()
            elif state is St.RequestFailed:
                m = failure_message(self._req.requestFailureReason())
                self._text.setText(f"{m.what}\n{m.why}\n{m.action}")
                self._show(retry=True)
            elif state in (St.Completed, St.Cancelled):
                self._finished = True
                self.accept()
            else:
                self._text.setText(self._hint or "Insert your security key.")
                self._show()
        except Exception:
            log.exception("security key dialog error")
            self.reject()

    def _collect_pin(self) -> None:
        pr = self._req.pinRequest()
        self._pin.clear()
        self._pin2.clear()
        if pr.reason is PinReason.Challenge:
            text = "Enter the PIN of your security key."
        else:
            text = f"Choose a new PIN for your security key (at least {pr.minPinLength} characters)."
        if pr.error is PinErr.WrongPin:
            text = message(MessageKey.PIN_WRONG, remaining=str(pr.remainingAttempts)).why + "\n" + text
        elif pr.error is not PinErr.NoError:
            text = "That PIN cannot be used. " + text
        self._text.setText(text)
        self._new_pin = pr.reason is not PinReason.Challenge
        self._show(pin=True, pin2=self._new_pin, ok=True)
        self._pin.setFocus()

    def _continue(self) -> None:
        state = self._req.state()
        if state is St.SelectAccount:
            item = self._accounts.currentItem()
            if item is not None:
                self._req.setSelectedAccount(item.text())
        elif state is St.CollectPin:
            pin = self._pin.text()
            if self._new_pin and pin != self._pin2.text():
                self._text.setText("The two PINs are different. Enter them again.")
                self._pin.clear()
                self._pin2.clear()
                return
            self._pin.clear()
            self._pin2.clear()
            self._req.setPin(pin)
            del pin

    def _do_retry(self) -> None:
        self._req.retry()

    def reject(self) -> None:
        self._pin.clear()
        self._pin2.clear()
        if not self._finished:
            self._finished = True
            try:
                self._req.cancel()
            except Exception:
                log.warning("cancel failed")
        super().reject()


class AuthUi:
    def __init__(self, parent: QWidget, keys_off: Callable[[], bool] = lambda: False) -> None:
        self._parent = parent
        self._keys_off = keys_off  # the snap's u2f-devices plug is not connected (ADR-0019)

    def handle(self, page: int, req: QWebEngineWebAuthUxRequest) -> None:
        hint = snap_access_message(("u2f-devices",)) if self._keys_off() else None
        d = SecurityKeyDialog(req, self._parent, hint)
        d.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        d.open()
