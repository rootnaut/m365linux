# Changelog

All notable changes to M365 Linux. Download packages from
[GitHub Releases](https://github.com/rootnaut/m365linux/releases).

## Unreleased

### Changed
- The tray icon no longer blinks. While the window is closed it shows Teams' unread number and a mail mark for new
  Outlook mail; while the app is minimised, the dock icon shows them.

### Fixed
- Teams is no longer slowed down while the window is closed or minimised, which could delay calls and notifications.

## 1.1.3

### Changed
- A slimmer top bar with sharp icons at any display scale, and no coloured border around the window.
- While an app loads, its icon in its own colour and "Opening Excel…" show instead of a black page.
- Scrolling is smooth, as in Chrome.
- In Teams, "Open in browser" opens the file in your default browser. A link to a file in a chat goes there too:
  Teams sends both the same way.

### Fixed
- In Excel, the pointer over the cells is a normal crosshair, not a yellow square.
- "Download a copy" in Excel, Word or PowerPoint inside Teams downloads the file.
- "Open in Desktop App" opens the file in the app's Excel, Word or PowerPoint tab.
- No more "certificate is not valid" message for a hidden background request of a page. Office's network-speed
  check, where it came from, is no longer requested at all.

## 1.1.2

### Changed
- Hovering an app tab or a button no longer shows its keyboard shortcut. The README lists them.
- When the snap needs your camera, microphone or security keys, the message names the switch to turn on in
  Settings › Apps, exactly as it appears there.
- The app no longer asks at start whether to check for updates. Settings has a Check for updates button,
  and the daily check stays there to turn on.
- Package files are named with the plain version, e.g. `m365linux_1.1.2_amd64.deb` instead of
  `m365linux_1.1.2-1_amd64.deb`.

### Added
- In the snap, you can share your screen in Teams. Turn on Cisco's OpenH264 video codec in Settings: the app
  downloads it from Cisco and checks it, then uses it after a restart. Turning it off deletes it.

### Fixed
- Teams calls and meetings have sound, microphone, camera and screen sharing again. Teams now takes a browser
  that keeps no permission answers for one that blocks the devices, so it listed none and never asked. The app
  still decides when Teams opens a device: your remembered answer, or its question.
- In the snap, calls have sound and a microphone: the app no longer drops the sound-server address that the
  snap gives it, so the browser engine found no speaker or microphone at all.
- In the snap, the dock icon shows Teams' unread number, and each new mail while you're away adds 1 to
  it until you come back. The snap can't put the Outlook picture on the dock icon as the .deb does.
- Excel workbooks of your organisation no longer stall while loading: the Microsoft 365 sign-in frame and
  Office's add-in frame inside them are allowed.

## 1.1.1

### Changed
- The snap runs the browser engine without its own sandbox, because the Snap Store allows that sandbox only
  for highly trusted publishers. The app checks the snap's confinement at every start instead and refuses to
  run without it. Every other package keeps the sandbox (see SECURITY.md).
- In the snap, camera, microphone and security keys start turned off. The app says once, after you sign in,
  that the camera and microphone need your permission in Settings › Apps › M365 Linux; the security-key window
  says the same for security keys. `m365linux --check` lists all three with the terminal command.

### Fixed
- Signing in with a passkey or security key no longer stops at an empty page: Microsoft's new passkey step is
  allowed.
- The snap starts on every machine: its graphics libraries are no longer dropped at start.

## 1.1.0

### Added
- Teams screen sharing works in the .deb: its browser engine uses the system's H.264 codecs (FFmpeg,
  OpenH264), which the package installs.
- Outlook signs in and loads together with Teams when the app starts, so mail notifications arrive from the
  start.
- Teams meetings and calls pop up on the desktop and stay until clicked; chats and mail play a sound. The
  tray icon blinks. The dock icon shows Teams' unread count at its top right, and the Outlook symbol at its
  bottom right while new mail waits (the symbol: deb, rpm and Arch packages, on GNOME).
- Right-click a link and choose Download to save the file without opening it: files on your organisation's
  SharePoint and OneDrive download directly (the app signs in to SharePoint in the background), folders open
  in the OneDrive or SharePoint tab, where SharePoint's Download makes a .zip.
- Outlook's meeting reminders pop up on the desktop (15 minutes before, Outlook's default) with an alarm
  sound and stay until clicked; a click shows Outlook, where Join, Snooze and Dismiss are. Teams on the web
  sends no reminder before a meeting. Needs Outlook's "Event reminders" set to the Reminders window
  (English Outlook for now).
- Back button and Alt+Left for the shown app, e.g. from a document back to Word's start page.
- Reload button and F5 for the shown app.
- Option to keep the Teams status Available while the app is open.

### Fixed
- Word, Excel and PowerPoint files of your organisation open in the app's Word, Excel and PowerPoint tabs
  again: the organisation lookup works with Microsoft's current sign-in, and with organisations whose
  SharePoint has its own web address.
- Links in Teams chats to your organisation's documents open in their app instead of the browser.
- The SharePoint and OneDrive tabs no longer stay white, and documents of your organisation in Word, Excel
  and PowerPoint no longer stop at a blank page: SharePoint may renew its sign-in from its own page.
- Files clicked on the Word, Excel and PowerPoint start pages open again (they opened in a new window that
  never loaded).
- Teams no longer stalls after a day without a reload or a new sign-in.
- Teams desktop notifications are no longer silently dropped.
- No white band while the window is resized in dark mode.

## 1.0.7

### Fixed
- The mouse pointer no longer turns into a large resize arrow over the whole window; the resize arrow
  appears only on the window's edge.

## 1.0.6

First public release.

### Added
- Teams, Outlook, Word, Excel, PowerPoint, OneDrive and SharePoint as tabs in one window, with one sign-in
  for work, school and personal accounts.
- Gatekeeper for every navigation, popup, permission and download; other websites open in the default
  browser.
- Advertising and Microsoft telemetry blocked; no telemetry of the app's own.
- Security keys (FIDO2), notifications, tray icon, Teams meeting links (`msteams:`), light and dark themes.
- Frameless window: the tab bar is the top of the window, with its own minimise, maximise and close buttons.
- Opt-in daily update notice.
- Packages: deb, rpm, Arch, AppImage, tar.gz.

### Fixed
- Sign-out from Teams or Outlook signs out of the app completely (after confirmation), so you can switch
  accounts.
- Sign-in no longer stops after "Stay signed in?".
- Enter after the security-key PIN continues.
- Teams Calendar stays inside Teams instead of breaking the Outlook tab.
- Starting the app again while it runs in the tray brings its window back, still maximised.
