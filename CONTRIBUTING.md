# Contributing to M365 Linux

Bug reports and pull requests are welcome on [GitHub](https://github.com/sysn00b/m365linux/issues).
For a bug, attach the output of `m365linux --check` and, if it helps, `m365linux --trace`.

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
- snap: `snapcraft pack` (recipe in [snap/snapcraft.yaml](snap/snapcraft.yaml)).

## Releasing

1. Set the new version in `pyproject.toml`, `uv.lock` (the `m365linux` entry) and `VERSION`. A test fails
   if `VERSION` and `pyproject.toml` differ; `VERSION` on `main` is what the app's update check reads.
2. Merge into `main`, build with `bash packaging/build.sh`, and create a GitHub release tagged
   `v<version>` with every file from `dist/` attached.
