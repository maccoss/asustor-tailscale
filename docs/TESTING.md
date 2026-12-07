# Testing

Four layers, from fastest to most realistic. Each catches problems the others can't.

| Layer | What it runs | Where | Command |
|---|---|---|---|
| Unit | Packer, validator, build script, consistency between package files | Any OS, no network | `python -m pytest` |
| Shell | The real service and install scripts against stub `tailscaled`/`tailscale` | Linux or WSL; CI also uses a BusyBox-only container | `sh tests/shell/run-all-shells.sh` |
| Integration | A built `.apk`, installed the way ADM does it, running the **real** `tailscaled` | Linux or WSL, downloads ~30 MB | `RUN_INTEGRATION=1 python -m pytest tests/test_integration.py` |
| Device | The installed package on a real NAS | The NAS, over SSH | `sudo sh tests/device/smoke.sh` |

## Unit tests (`tests/test_*.py`)

- `test_apkg.py`: APK round trips; zip member order; tar layout matching ASUSTOR's
  tool (a `.` root, `./` prefixes, root ownership); reproducibility; unsafe paths; and
  every validator rule (CRLF, `#!/bin/bash`, icon size, file name, architecture names,
  binaries for the wrong CPU, and so on).
- `test_build.py`: builds against a fake pkgs.tailscale.com served from a temporary
  folder. Covers checksum mismatches, a corrupted cache, offline builds, wrong-CPU
  binaries and CRLF in package files.
- `test_package_files.py`: the web port agrees across `config.json`, the settings file
  and the script defaults; settings are documented where they are used; ports avoid
  the other Tailscale apps and ADM; and the two copies of the "another Tailscale is
  running" check stay identical.

## Shell tests (`tests/shell/`)

`run.sh` installs the package into a temporary folder, replaces `tailscaled`,
`tailscale`, `modprobe` and `mknod` with stubs (`tests/shell/stubs/`) that record how
they were called, and drives `bin/tailscale-adm` and the `CONTROL/*.sh` hooks through:

- TUN available, missing, or failing at start (automatic fallback to userspace)
- daemon crashes, slow starts, stale pid files, a daemon that ignores SIGTERM
- settings overrides, log rotation, auth-key login, the login-link request
- another `tailscaled` already running (start and pre-install both refuse)
- install, upgrade (state and settings survive the package folder being replaced),
  and uninstall

ADM's `/bin/sh` is BusyBox ash, so the suite runs under BusyBox, dash and bash.
`TEST_SH="busybox sh" busybox sh tests/shell/run.sh upgrade` runs the tests whose
names contain "upgrade" under one shell.

On Windows, use WSL: `wsl sh tests/shell/run-all-shells.sh` from the repository
folder (install `busybox` in WSL with `sudo apt install busybox`).

## Integration tests (`tests/test_integration.py`)

Builds the package for the machine's CPU, unpacks it the way ADM does, and runs it
through ADM's hook scripts with the real `tailscaled` in userspace mode, as an ordinary
user. Checks:

- the daemon starts, `status` and `diag` report correctly, and the real CLI connects
- the web UI serves status, and its CSRF rules behave as the login flow expects
- **Log In returns a login link immediately on a never-logged-in node**
  (`RUN_NETWORK_TESTS=1`, contacts Tailscale's servers); this is the bug that sent
  this project looking for a better package
- the node identity (`tailscaled.state`) survives a restart and a full upgrade
- `stop` leaves nothing running and `tailscaled` exits cleanly on SIGTERM

In WSL:

```sh
python3 -m venv ~/.venvs/asustor-tailscale && ~/.venvs/asustor-tailscale/bin/pip install pytest
RUN_INTEGRATION=1 RUN_NETWORK_TESTS=1 ~/.venvs/asustor-tailscale/bin/python -m pytest tests/test_integration.py -v
```

## On the NAS (`tests/device/smoke.sh`)

After installing, copy the script over and run it as root:

```sh
scp tests/device/smoke.sh admin@<nas>:/tmp/
ssh admin@<nas> 'sudo sh /tmp/smoke.sh'
```

It checks what only real hardware can: the binaries run on the NAS's CPU, ADM
registered the boot script, the daemon is in kernel TUN mode with a `tailscale0`
interface, the web UI answers, no other Tailscale is running, and, once logged in,
the Tailscale address and `tailscale netcheck` (including whether UDP gets through).
Run it after every install or upgrade, and after ADM updates.

## Manual checks before a release

The automated layers can't drive ADM itself. On a NAS, check once per release:

1. Manual Install of the new `.apk` over the previous version keeps the NAS logged in
   (same Tailscale IP, no new login).
2. Reboot the NAS; it comes back online in the tailnet without anyone logging in.
3. The ADM desktop icon opens the web UI.
4. Disable and re-enable the app in App Central; `smoke.sh` passes afterward.
