# Contributing to M365 Linux

Thank you for helping. You do not need to write code to make a difference: testing on your
distribution, reporting what breaks and answering other users' questions help just as much.

## Ways to contribute

### Test the app on your system

Every distribution, desktop and organisation behaves a little differently, and the app can only be
tested on a few of them. Testing a release is the most useful thing you can do:

1. Install the package for your distribution from the
   [latest release](https://github.com/rootnaut/m365linux/releases/latest) (see the
   [README](README.md#installation)).
2. Run `m365linux --check` and keep the output: it shows whether the sandbox, screen sharing and
   security keys work on your system.
3. Go through the everyday things:
   - sign in (with your usual method: password, Authenticator, security key) and "Stay signed in?"
   - Teams: chats, a call or meeting, screen sharing, notifications, the Calendar
   - Outlook: mail, calendar, attachments (download and upload)
   - Word, Excel and PowerPoint: open and edit a file
   - close the window (it stays in the tray), start the app again, sign out and in
4. Tell us how it went: a short note in
   [Discussions › Testing](https://github.com/rootnaut/m365linux/discussions) ("Fedora 43, GNOME,
   work account: all fine except …") is very welcome, even when everything works. Anything broken
   becomes an issue (below).

### Ask, suggest, share: Discussions

Use [GitHub Discussions](https://github.com/rootnaut/m365linux/discussions) for questions ("how do
I…?"), ideas for new features, and test reports. Open the **Discussions** tab, choose **New discussion**,
pick a category (Q&A, Ideas, Testing) and write your post.

### Report a bug: Issues

Open the [Issues](https://github.com/rootnaut/m365linux/issues) tab and choose **New issue**. A good
report has:

- what you did, what you expected, and what happened instead;
- your distribution and version, desktop (GNOME, KDE, …), X11 or Wayland, and how you installed the app
  (deb, rpm, Arch, AppImage, snap);
- the output of `m365linux --check`;
- if a page does not load or opens in the wrong place: start the app with `m365linux --trace`, repeat the
  problem, and attach the lines from that moment (they list the addresses that were allowed or blocked,
  no passwords or page content);
- a screenshot, if it helps.

Search the existing issues first; if yours is already there, add your details to it instead.
Security problems are reported as issues too, except vulnerabilities that could be used against people
before a fix exists: see [SECURITY.md](SECURITY.md).

### Contribute code or documentation

1. Open an issue or a discussion first for anything bigger than a small fix, so we can agree on the
   approach.
2. Fork the repository, create a branch from `dev`, and make your change.
3. Run the tests and code checks (below); add a test for new behaviour.
4. Open a pull request against `dev`, describing what changed and why.

Changes to the gatekeeper (`src/m365linux/domain`) need a test for every new rule: it decides what
loads inside the app.

## Run from source

Requires Python 3.12, a Linux desktop (X11 or Wayland) and one system library Qt needs to open windows:

```sh
sudo apt install libxcb-cursor0
```

### With uv

```sh
uv sync
uv run m365linux                # start (add --trace to see what is allowed/blocked)
```

### With pip

Pinned versions; every download is checked against its hash.

```sh
python3 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.txt -r requirements-dev.txt
.venv/bin/pip install --no-deps -e .
.venv/bin/python -m m365linux   # start (add --trace to see what is allowed/blocked)
```

Dependencies are declared in `pyproject.toml`. After changing them, refresh the pinned files with
`uv export --no-dev -o requirements.txt` and `uv export --only-dev -o requirements-dev.txt`.

## Tests

The tests open real windows, so they run inside a virtual display (`xvfb-run`, package `xvfb`). Each run
writes a JUnit report to `reports/junit.xml`.

```sh
xvfb-run -a uv run pytest                    # with uv
xvfb-run -a .venv/bin/python -m pytest       # with pip
```

Code checks (style, types, layer rules):

```sh
uv run ruff check . && uv run mypy && uv run lint-imports                 # with uv
.venv/bin/ruff check . && .venv/bin/mypy && .venv/bin/lint-imports      # with pip
```

## Build the packages

- deb, rpm, Arch, AppImage and tar.gz: `bash packaging/build.sh`. Output goes to `dist/` (git-ignored); the
  recipes are in [packaging/](packaging/).
- snap: `snapcraft pack` (recipe in [snap/snapcraft.yaml](snap/snapcraft.yaml)); it needs the H.264 engine in
  `tools/engine/overlay/` from `packaging/build-engine.sh` (ADR-0020).
- Owner builds only, with H.264 for Teams screen sharing (ADR-0017): `bash packaging/build-engine.sh` first. It
  lists the Ubuntu packages it needs if any are missing, and takes several hours; `build.sh` then picks it up for
  the .deb. Users never need any of this: the .deb depends on the system codec packages it uses.

## Releasing

1. Set the new version in `pyproject.toml`, `uv.lock` (the `m365linux` entry) and `VERSION`. A test fails
   if `VERSION` and `pyproject.toml` differ; `VERSION` on `main` is what the app's update check reads.
2. `dev` → `pre-main` (review and test) → `main`. Build from `main` with `bash packaging/build.sh` and
   create a GitHub release tagged `v<version>` with every file from `dist/` attached.
