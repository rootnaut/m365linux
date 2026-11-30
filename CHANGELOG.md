# Changelog

All notable changes to M365 Linux. Download packages from
[GitHub Releases](https://github.com/sysn00b/m365linux/releases).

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
