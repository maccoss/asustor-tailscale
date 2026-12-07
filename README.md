# Tailscale for ASUSTOR ADM (native package)

An App Central package that runs [Tailscale](https://tailscale.com/) directly on an
ASUSTOR NAS, so you can reach the NAS from anywhere without opening ports on your
router. No Docker required.

It exists because the App Central options have problems:

- **Tailscale (Docker), `tailscale-docker`**: needs Docker. Its desktop icon opens the
  web UI through ADM's HTTPS reverse proxy, and on a NAS that has never logged in, the
  **Log In** button does nothing (see [Why "Log In" did nothing](#why-log-in-did-nothing)).
- **`tailscale-native`** (community): native like this one, but ships a different build
  per model and has no automated tests.
- The GitHub projects this started from ([chilic/asustor-tailscale](https://github.com/chilic/asustor-tailscale),
  [charlieporth1/asustor-tailscale](https://github.com/charlieporth1/asustor-tailscale)) stopped short
  of login, reconnect after reboot and upgrades, and their packaging script no longer runs.

This package borrows from Tailscale's own [Synology](https://github.com/tailscale/tailscale/tree/main/release/dist/synology)
and [QNAP](https://github.com/tailscale/tailscale/tree/main/release/dist/qnap) packages:
run `tailscaled` natively with its state in the package folder, and fall back to
userspace networking when the kernel TUN device is unavailable.

## Which file to install

| Your NAS | Package |
|---|---|
| Intel or AMD models: Flashstor (FS67xx, FS68xx), AS67xx, AS54xx, AS53xx, AS66xx, AS65xx, AS63/64xx, AS61/62xx, AS31/32xx, AS70/71xx | `tailscale-adm_<version>_x86-64.apk` |
| 64-bit ARM: AS33xx, AS11xx, AS40xx | `tailscale-adm_<version>_arm64.apk` |
| Older 32-bit ARM, such as AS10xx | `tailscale-adm_<version>_arm.apk` |

A Flashstor 6 Gen2 (FS6806X) uses the **x86-64** package. Minimum ADM version: 4.1.

## Install

1. **Remove any other Tailscale app first.** In App Central, stop and uninstall
   *Tailscale* (`tailscale-docker`) or *tailscale-native*. Two copies of Tailscale on
   one NAS fight over the network, so this package refuses to install or start while
   another is running.
2. Download the `.apk` for your NAS from [Releases](../../releases), or [build it](#building).
3. In ADM open **App Central → Manual Install**, choose the `.apk` and install it.
   ADM warns that the app is not from App Central; that is expected for a manually
   installed package. **Leave "Enable port forwarding" unchecked.** Tailscale needs no
   open ports. If your router has UPnP on, that box would open port 41641 on it.
   That's harmless but unnecessary.

## Log in

1. Click the **Tailscale (native)** icon on the ADM desktop. It opens
   `http://<your-nas>:8390`.
2. Click **Log In**. A new tab opens on login.tailscale.com. Sign in and approve the NAS.
   - If no tab opens, your browser blocked the popup. Allow popups for the NAS address,
     or use the next option.
3. Or log in over SSH: `sudo tailscale-adm status` prints the login link
   (`to log in, open: https://login.tailscale.com/a/...`); open it in any browser.
   `sudo tailscale up` works too.

Then, in the [Tailscale admin console](https://login.tailscale.com/admin/machines),
consider **Disable key expiry** for the NAS so it never drops off the tailnet.

To reach the NAS remotely, install Tailscale on your laptop or phone, log in to the
same tailnet, and open ADM at `http://<nas-tailscale-name>:8000` (or the NAS's
`100.x.y.z` address, shown by `tailscale ip -4`; use your own ADM port if you changed
it). SMB, SSH and other NAS services work the same way. For example, in Windows map
`\\<nas-tailscale-name>\home` and sign in with your ADM account.

**If ADM Defender's firewall is on, nothing will connect until you allow Tailscale's
addresses.** See [The NAS is on the tailnet, but nothing connects](#the-nas-is-on-the-tailnet-but-nothing-connects).

### Unattended login with an auth key

Create an auth key in the admin console (**Settings → Keys**), then over SSH:

```sh
echo 'tskey-auth-...' | sudo tee /usr/local/AppCentral/tailscale-adm/etc/authkey >/dev/null
sudo chmod 600 /usr/local/AppCentral/tailscale-adm/etc/authkey
sudo tailscale-adm restart
```

The key is only used while the NAS is logged out, and it is kept across upgrades.

## Settings

Settings live in `/usr/local/AppCentral/tailscale-adm/etc/tailscale-adm.conf` (kept
across upgrades; the file documents each one). After editing, run
`sudo tailscale-adm restart` or restart the app in App Central.

| Setting | Default | Meaning |
|---|---|---|
| `TS_PORT` | `41641` | UDP port for WireGuard traffic. Forwarding it on your router is optional and can make direct connections likelier. |
| `TS_WEB_PORT` | `8390` | Web UI port (`0` turns the web UI off). The ADM icon always opens 8390. Never forward this port to the internet. |
| `TS_WEB_ADDR` | `0.0.0.0` | Address the web UI listens on |
| `TS_TUN_MODE` | `auto` | `auto`, `kernel` or `userspace` (see below) |
| `TS_FIREWALL_MODE` | auto-detect | `iptables` or `nftables` |
| `TS_DAEMON_ARGS` | | Extra `tailscaled` flags |

Everything else, such as subnet routes, exit node, DNS and Tailscale SSH, is a
Tailscale preference that persists by itself. Set it once with `tailscale set`:

```sh
sudo tailscale set --advertise-routes=192.168.1.0/24   # reach your whole LAN through the NAS
sudo tailscale set --accept-dns=false                  # keep the NAS's own DNS settings
```

**Networking modes.** With the kernel TUN device (`kernel`, the normal case), the NAS
gets a real `tailscale0` interface and everything works both ways. If the TUN device
can't be set up, `auto` falls back to `userspace` networking. Other devices can still
reach the NAS, but programs *on* the NAS (backup jobs, for example) cannot open
connections to other tailnet devices.

## Commands

`tailscale`, `tailscaled` and `tailscale-adm` are on the PATH over SSH:

```sh
sudo tailscale-adm status     # running?, networking mode, login state and login link
sudo tailscale-adm diag       # everything useful for troubleshooting
sudo tailscale-adm restart
sudo tailscale-adm login      # interactive login from the shell
sudo tailscale status         # the normal Tailscale CLI
```

## Troubleshooting

Start with `sudo tailscale-adm diag`. Logs are in `/usr/local/AppCentral/tailscale-adm/var/log/`.

- **"another tailscaled is already running"**: another Tailscale app is still active.
  Stop and uninstall it in App Central, then start this one.
- **Running in userspace networking unexpectedly**: the log explains why the TUN device
  was unavailable. Set `TS_TUN_MODE=kernel` to make start fail loudly instead.
- **Netfilter or iptables errors in `tailscaled.log`**: set `TS_FIREWALL_MODE=iptables`
  (or `nftables`) and restart.
- **NAS name resolution breaks after login**: `sudo tailscale set --accept-dns=false`.
- **`MARK: bad value for option "--set-mark"` in the log or `tailscale status`**: the ADM
  kernel lacks the iptables `MARK` extension, so Tailscale can't set up its forwarding
  rules. Reaching the NAS itself still works; only using the NAS as a subnet router or
  exit node is affected.

### The NAS is on the tailnet, but nothing connects

Symptoms: the NAS shows as connected in the admin console and `tailscale ping` to it
succeeds, but ordinary ping, SMB (`\\100.x.y.z\home`), ADM and the web UI all time out.
Windows may ask for credentials and then fail, or report that the path isn't found.

The usual cause is **ADM Defender's firewall**. When it's set to allow only your home
network, it drops everything else, including traffic arriving over Tailscale. Tailscale's
own ACLs never come into it, and no router port forwarding is needed or helps.

To fix it, open **ADM Defender → Firewall** and add an allow rule:

| Field | Value |
|---|---|
| Network interface | All |
| Action | Allow |
| Source | IP range, IPv4 |
| IP range | `100.64.0.1` ~ `100.127.255.254` (Tailscale's address range, `100.64.0.0/10`) |
| Ports | All |
| Applies to Docker | No, or Yes to also reach Docker apps over Tailscale |

That range is only reachable from devices logged in to your tailnet, so this doesn't
open the NAS to the internet. If your home network isn't already on the list, add it
the same way (for example `192.168.1.1` ~ `192.168.1.254`).

ADM's firewall is built on nftables, so `iptables -S` doesn't show it. To see it over SSH:

```sh
sudo nft list table ip Asustor_Firewall_V4
```

Look for a final `drop` in the `Filter` chain, with no rule accepting `100.64.0.0/10` or
`tailscale0` before it. The package doesn't add an exception itself: ADM rewrites this
table whenever its firewall settings change, and the choice belongs to you.

## Why "Log In" did nothing

There are two separate problems, both in the official Docker app, and this package
avoids both:

1. **On a NAS that has never logged in, the button hangs.** The Tailscale web UI's
   **Log In** button asks `tailscaled` to start without requesting an interactive login,
   then waits for a login link that never arrives. The page simply sits there. This
   package starts a login in the background whenever the NAS is logged out, so the link
   is ready and the button opens it at once. `test_log_in_button_returns_login_url` in
   the integration tests checks this against the real `tailscaled`.
2. **The link opens in a popup** after the request finishes. Browsers may block it,
   especially if the request was slow. If nothing opens, look for the blocked-popup
   icon in the address bar, or get the link from `tailscale-adm status`.

The Docker app also opens its UI through ADM's HTTPS reverse proxy (port 22689). That
works in browsers, but the proxy rewrites the `Host` header, so anything that doesn't
send `Sec-Fetch-Site` fails the web UI's CSRF check. This package serves plain HTTP
directly.

## Uninstall

Uninstall from App Central. The daemon stops and removes its routes, and the package
folder (including the Tailscale identity) is deleted. Remove the machine from the
admin console too.

## Building

Needs Python 3.10+ and nothing else, on Windows, macOS or Linux:

```sh
python tools/build.py                      # all architectures, pinned version (TAILSCALE_VERSION)
python tools/build.py --arch x86-64        # one architecture
python tools/build.py --version latest     # newest stable Tailscale
python tools/inspect_apk.py dist/tailscale-adm_*_x86-64.apk   # look inside and validate
```

The build downloads Tailscale's official static binaries from pkgs.tailscale.com,
verifies their published SHA-256 checksums, packs them with `package/`, and validates
each `.apk` against the ASUSTOR APKG 2.0 rules, including that the binaries match the
target CPU. Output goes to `dist/` with a `SHA256SUMS` file. Builds are reproducible:
the same inputs give byte-identical packages.

To release, write `release-notes/v<tailscale-version>-r<revision>.md`, commit it, then
push the matching tag (for example `v1.106.4-r2`). The release workflow builds every
architecture and publishes the notes file as the release description; it refuses a tag
without one. Leave a published release's notes file unchanged.
A weekly workflow opens a pull request when Tailscale publishes a new stable version.

## Testing

See [docs/TESTING.md](docs/TESTING.md). In short:

```sh
python -m pytest                                   # packaging and config tests (any OS)
sh tests/shell/run-all-shells.sh                   # service scripts under BusyBox, dash, bash (Linux/WSL)
RUN_INTEGRATION=1 RUN_NETWORK_TESTS=1 python -m pytest tests/test_integration.py   # real tailscaled (Linux/WSL)
sudo sh tests/device/smoke.sh                      # on the NAS, after installing
```

## Layout

```
package/              becomes /usr/local/AppCentral/tailscale-adm on the NAS
  CONTROL/            ADM metadata and hooks (config.json.in, start-stop.sh, install hooks)
  bin/tailscale-adm   the service script: start, stop, status, login, diag
  etc/                default settings
tools/                build.py, apkg.py (APK reader, writer and validator), inspect_apk.py
tests/                pytest suites, shell suite with stub tailscaled, on-device smoke test
release-notes/        one file per release, published as its description
```

Not affiliated with Tailscale Inc. or ASUSTOR. Tailscale is a trademark of Tailscale Inc.
