# diskview

[![CI](https://github.com/MrSuttonmann/diskview/actions/workflows/ci.yml/badge.svg)](https://github.com/MrSuttonmann/diskview/actions/workflows/ci.yml)

A friendly terminal UI for seeing where your disk space went.

![diskview: the filesystems overview, then exploring a home folder by size](https://raw.githubusercontent.com/MrSuttonmann/diskview/main/docs/demo.gif)

- **Overview:** every mounted filesystem and how full it is.
- **Live results:** folders fill in and re-sort while the scan runs, and you can open any folder before the scan reaches it.
- **Parallel:** scanning is spread across CPU cores.
- **Largest files:** press `t` to list the biggest files anywhere below a folder.
- **Careful deletes:** always asks first, and refuses to delete a folder with another disk mounted inside it.

Linux only. Needs Python 3.10 or later and nothing else.

## Install

### apt (Debian, Ubuntu, Raspberry Pi OS)

Add the repository once, and updates arrive with `apt upgrade`:

```sh
sudo curl -fsSLo /usr/share/keyrings/diskview.gpg https://MrSuttonmann.github.io/diskview/diskview.gpg
echo "deb [signed-by=/usr/share/keyrings/diskview.gpg] https://MrSuttonmann.github.io/diskview stable main" \
  | sudo tee /etc/apt/sources.list.d/diskview.list
sudo apt update
sudo apt install diskview
```

Or download the `.deb` from the [latest release](https://github.com/MrSuttonmann/diskview/releases/latest) and run `sudo apt install ./diskview_*_all.deb`.

### pipx

```sh
pipx install git+https://github.com/MrSuttonmann/diskview
```

## Use

```sh
diskview            # list the mounted filesystems
diskview ~          # scan a folder
sudo diskview /     # scan everything, including folders only root can read
```

| Key | Action |
| --- | --- |
| `↑` `↓` or `j` `k` | Move |
| `Enter`, `→` or `l` | Open |
| `Backspace`, `←` or `h` | Go up |
| `s` | Sort by size, name or item count |
| `a` | Switch between disk usage and apparent size |
| `t` | Largest files below this folder |
| `d` | Delete (asks first) |
| `r` | Rescan |
| `m` | Back to the filesystems |
| `?` | Help |
| `q` | Quit |

The mouse works too. See `diskview --help` for the options.

Sizes are real disk usage, like `du`, and hard-linked files are counted once. Other filesystems mounted inside a folder are listed but not scanned unless you open them or use `--cross-fs`.

## Develop

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest
ruff check . && ruff format --check . && mypy
```

The code is in `src/diskview`:

| Module | Contents |
| --- | --- |
| `scanner.py` | The parallel scanner |
| `tree.py` | The folder tree it builds |
| `listing.py` | The rows shown for a folder, and sorting |
| `mounts.py` | Mounted filesystems |
| `ui.py` | The curses interface |
| `fmt.py` | Sizes, bars and text trimming |
| `cli.py` | Command-line options |

To build the Debian package:

```sh
sudo apt install debhelper dh-python pybuild-plugin-pyproject python3-all \
  python3-hatchling python3-pyte python3-pytest
dpkg-buildpackage -us -uc -b    # writes ../diskview_*_all.deb
```

## Releasing

1. Set the new version in `src/diskview/__init__.py`, and add an entry for it to `debian/changelog`. A test checks that they match.
2. Commit, then push a matching tag: `git tag v1.0.1 && git push origin main v1.0.1`

GitHub Actions then tests and builds the `.deb`, attaches it to a GitHub release, and updates the apt repository.

### Setting up the apt repository (once)

1. In the GitHub repository, go to **Settings → Pages** and set the source to **GitHub Actions**.
2. In **Settings → Environments → github-pages**, allow deployments from tags matching `v*`.
3. Create a signing key and give it to GitHub Actions:

   ```sh
   gpg --batch --passphrase '' --quick-generate-key 'diskview apt repository' ed25519 sign never
   gpg --armor --export-secret-keys 'diskview apt repository' | gh secret set APT_SIGNING_KEY
   gh variable set APT_REPO --body true
   ```

Keep a backup of the key. If it is lost, everyone has to install a new one before they can update.

## License

[MIT](LICENSE)
