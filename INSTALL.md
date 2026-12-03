# Cachy-Void-Update Installation & Provisioning Manual

Cachy-Void is a performance overlay for stock Void Linux: CachyOS-style tuning
(hardware-targeted `-march`/`-O3` userland, a BORE-patched low-latency kernel,
aggressive sysctl/zram/udev) applied **without** giving up Void's fortes — runit
stays PID 1, no systemd, and XBPS dependency resolution is left clean. A Python
update engine keeps a small allowlist of packages locally compiled and, when you
opt in, regenerates and boot-tests a custom `linux-cachy` kernel.

This manual covers the automated path (recommended) and the manual equivalent,
and documents exactly what lands on your system.

> The authoritative design lives in [`architecture.md`](architecture.md); this
> document is the operational how-to.

---

## 1. System Prerequisites & Dependencies

The host needs a build toolchain to compile source packages with `xbps-src` and
`xtools` to introspect the running system. Install them as root:

```bash
sudo xbps-install -Sy git xtools base-devel
```

Notes:

- `git` — to clone `void-packages` and this repository.
- `xtools` — provides `xcheckrestart`, `xgensum`, `vkpurge`, etc.
- `base-devel` — the compiler/toolchain metapackage `xbps-src` builds against.

There is **no** `xbps-src` package — `xbps-src` is a script that ships *inside*
the `void-packages` checkout (set up in §3). Trust verification of the BORE patch
uses SHA-256 pinning (`bore.lock`, §6), so no separate signature tool is needed.

---

## 2. Quick Start (Automated Bootstrap)

### 2.0 One-line install ([`get.sh`](get.sh))

On a completely fresh Void install you can skip §1 and the manual clone
entirely — `xbps-fetch` ships with xbps itself, so this single pasted line
needs nothing pre-installed. Run as **your regular user** (not root):

```bash
xbps-fetch https://raw.githubusercontent.com/Tubifix77/cachy-void/main/get.sh && sh get.sh
```

If `curl` is already installed, the pipe form works too:

```bash
curl -fsSL https://raw.githubusercontent.com/Tubifix77/cachy-void/main/get.sh | sh
```

`get.sh` installs `git` if missing, clones this repository to `~/cachy-void`
(override with `CACHY_VOID_DIR=…`), and hands off to `bootstrap.sh` below.
Arguments are forwarded through `bootstrap.sh` to `deploy.sh`, so §4's opt-in
flags ride along:

```bash
sh get.sh --with-networkmanager --with-branding
# pipe form:  curl -fsSL …/get.sh | sh -s -- --with-networkmanager
```

Two things to know:

- **The clone at `~/cachy-void` is permanent by design** — it is the overlay's
  source tree (deploy installs from it) and your uninstaller
  (`sudo ~/cachy-void/deploy.sh --uninstall`). Don't delete it after install;
  re-running `get.sh` later refreshes it with `git pull --ff-only`.
- The script is wrapped in a `main()` invoked only on its last line, so a
  truncated download executes nothing; when piped, it rebinds stdin to
  `/dev/tty` so the sudo password and `[Y/n]` prompts still work.

### 2.1 From a clone ([`bootstrap.sh`](bootstrap.sh))

If you'd rather clone yourself, `bootstrap.sh` is the same fastest,
least error-prone route. Run it as **your regular user** (not root) — it
escalates with `sudo` only where required. Any arguments are forwarded to
`deploy.sh` (e.g. `./bootstrap.sh --with-networkmanager`):

```bash
git clone https://github.com/Tubifix77/cachy-void.git
cd cachy-void
./bootstrap.sh
```

`bootstrap.sh` performs the whole provisioning end to end:

1. Verifies you are a non-root user with working `sudo`.
2. Derives the kernel tracking state from `uname -r` (e.g. running `6.12.34_1`
   ⇒ tracked series `linux6.12`, known-good kernel `6.12.34_1`).
3. Installs the prerequisites from §1.
4. Ensures a `void-packages` checkout at `~/void-packages` (clones it and runs
   `./xbps-src binary-bootstrap` if missing).
5. Runs `deploy.sh --with-grub` (see §4) — which also **generates a default
   `/etc/cachy-void/updater.toml`** (§6.1) — and seeds the initial
   `kernel-state.json` matrix.

Override the checkout location with an environment variable:

```bash
VOID_PACKAGES=/srv/void-packages ./bootstrap.sh
```

When it finishes: **review the generated `/etc/cachy-void/updater.toml`** (its
`[packages]` allowlist), and — only if you want the BORE kernel — **pin `bore.lock`
for your kernel series** (§6.2). Then go to §7 (First Update). The performance
overlay, gaming layer, and runtime tuning all work without the kernel step; the
desktop look and unattended updates are opt-in (`--with-branding`, `--with-schedule`).

---

## 3. Obtaining void-packages (manual)

If you did not use `bootstrap.sh`, set up `void-packages` yourself:

```bash
git clone https://github.com/void-linux/void-packages.git ~/void-packages
cd ~/void-packages
./xbps-src binary-bootstrap        # run as a NON-root user
```

`xbps-src` refuses to run as root; use an unprivileged user that owns the
checkout.

---

## 4. System Provisioning (`deploy.sh`)

[`deploy.sh`](deploy.sh) installs the static configuration, mirrors the Python
engine into the system, provisions the runit services, and (with `--with-grub`)
performs the sanctioned bootloader edits. Run it as **root**:

```bash
sudo ./deploy.sh --with-grub --user "$USER" --void-packages ~/void-packages
```

Key flags:

| Flag | Purpose |
|---|---|
| `--user NAME` | The unprivileged updater user (gets the sudoers grants). |
| `--void-packages DIR` | Path to your `void-packages` checkout. |
| `--with-grub` | Adds `usbcore.autosuspend=-1` to the kernel cmdline **and** sets `GRUB_DEFAULT=saved` (required for one-shot kernel boot-testing). |
| `--with-schedule` | Also **enable** the §4.9 `cachy-void-update` runit timer for unattended daily `--sync`+`--commit`. Without it the service is provisioned but left disabled (opt-in). **This includes the kernel** — an unattended run can start a multi-hour `linux-cachy` build on its own, so the install says so out loud and `--status` names it in every report while it is on. Undo with `sudo rm /var/service/cachy-void-update`. **Or keep it and drop the kernel from it:** set `SCHEDULE_KERNEL=no` in `/etc/sv/cachy-void-update/conf` and the nightly run becomes `--commit --yes --no-kernel` — base and overlay current every night, BORE builds waiting for your press. Pause it temporarily from the updater window (*Nightly updates…*) or `cachy-void-update --schedule pause`. **Or wave off just one night's compile:** *Skip tonight's kernel* in that same dialog, or `cachy-void-update --skip-kernel-tonight` — the run still applies package updates, and it is one-shot, so the next night behaves normally. While the service is enabled and kernel-scoped, the tray warns ~10 minutes before a build starts (`CACHY_NIGHTLY_WARN_MIN`), shows the run while it is happening, and says once when it has finished. |
| `--hud-profile auto\|full\|minimal` | Which MangoHud config to install (§3.4). **`auto`** (default) picks `minimal` on a legacy NVIDIA Optimus laptop (driver ≤ 470 — GPU sensors read a misleading 0%) and `full` everywhere else. Force with `full`/`minimal`. |
| `--with-branding` | Install the opt-in **void-tactical** LXQt desktop toolkit (Kvantum, Papirus, Plank, Rofi, Conky, Picom) + the `cachy-branding` applier + theme assets. Apply the look afterwards as your user: `cachy-branding` (see §14). |
| `--no-multilib` | Skip 32-bit gaming support. By default the gaming stage enables Void's **multilib** repository and installs the 32-bit driver libraries for the detected GPU, because the Steam client itself is 32-bit and Void's `steam` package declares **no** 32-bit dependencies of its own — without this, 32-bit titles and the 32-bit MangoHud/vkBasalt overlays silently do not work. Pass this to leave the host's repositories untouched. |
| `--no-tray` | Skip the updater's **tray indicator** autostart. By default the install adds an (ungated) `/etc/xdg/autostart` entry so a small icon quietly notices pending updates — and a kernel staged for its first boot — in whichever desktop you use, opening the updater window on a click. It holds no privileges: it runs one read-only probe (`cachy-void-update --pending`) on a lazy three-hour cadence and announces something once rather than repeatedly. Pass this to install the program but leave your panel alone; you can also just delete `/etc/xdg/autostart/cachy-updater-tray.desktop`. |
| `--with-networkmanager` | Install a laptop **WiFi picker**: NetworkManager + **nm-tray** (the Qt/LXQt tray applet whose icon themes correctly — *not* nm-applet), enable the NM runit service, and disable the conflicting `dhcpcd`. Void ships no network GUI by default; this is the roaming-WiFi setup for laptops. Briefly cycles the network when it swaps the stack. See **§15** for why, the lighter alternatives that keep `dhcpcd`, and how to revert. |
| `--march ARCH` | Compiler ABI level. Default: **auto-detected** from `/proc/cpuinfo` via the §1.2 ladder (v4 → v3 → v2 → baseline), so pre-Haswell CPUs get `x86-64-v2` automatically instead of SIGILL-ing on v3 binaries. Pass explicitly to override (e.g. when provisioning a disk for a different machine via `--root`). |
| `--jobs N` | Build parallelism (default: `nproc`). |
| `--tag NAME` | Ledger tag for this run (`core` default; use `test`/`opt` per route — see §9). |
| `--root DIR` | Offline mode: operate on a *mounted* Void tree from a rescue distro (see §11). |
| `--log` | Print the change ledger (type, tag, timestamp, target). |
| `--simulate` | Lay down files but skip runit service enablement (auto-enabled on WSL2/virtualized hosts). |
| `--dry-run` | Print planned actions without changing anything. |
| `--uninstall` | Revert every change (see §9). |
| `--uninstall-tag NAME` | Revert only the changes recorded under one tag. |
| `--uninstall-item PATH` | Revert a single ledger item (exact target path/name). |

`deploy.sh` is idempotent and fully reversible: every change is recorded in a
manifest, pre-existing files are backed up before being replaced, and the
sudoers fragment is validated with `visudo -c` before it is ever activated.

---

## 5. What Gets Installed

| Path | Contents |
|---|---|
| `/usr/libexec/cachy-void-updater/` | Mirrored Python engine (`cachy_void_update.py`, `engine/`, `bore.lock`). |
| `/etc/cachy-void/updater.toml` | Updater configuration (`deploy.sh` generates a default; edit to taste — §6). |
| `/etc/cachy-void/cachy-fragment.config` | Kernel `.config` fragment (BORE, 1000 Hz, full preempt…). |
| `/var/lib/cachy-void/kernel/kernel-state.json` | Kernel tracking + boot-test state machine. |
| `/etc/xbps.d/00-cachy-overlay.conf` | Registers the local optimized repo ahead of the mirror. |
| `<void-packages>/etc/conf` | Compiler profile (`-march=… -O3 -pipe`, ccache). |
| `/etc/sysctl.d/99-cachy-gaming.conf` | Gaming sysctl profile. |
| `void-repo-multilib` (+ `-nonfree` if your host uses nonfree) | **Packages, not files.** Enables Void's 32-bit repository so Steam/Proton and the 32-bit overlays work; ledger-recorded, removed again by `--uninstall`. Skip with `--no-multilib` (§12). |
| 32-bit driver libs: `nvidia<series>-libs-32bit` *or* `mesa-dri-32bit`, plus `libglvnd-32bit` + `vulkan-loader-32bit` | Chosen from the driver actually installed. Optional installs — a miss warns rather than failing the deploy. |
| `/etc/udev/rules.d/60-ioschedulers.rules` | Per-medium I/O schedulers. |
| `/etc/udev/rules.d/{20-audio-pm,40-rtaudio-perms,50-sata-alpm,71-nvidia-runtime-pm}.rules` | CachyOS-settings parity (§3.3): HDA power-save off on AC (anti-crackle), RT-audio timer/latency device perms, SATA ALPM off, NVIDIA dGPU allowed to power down when idle (Turing-or-newer laptops; no effect on older cards). |
| `/etc/modprobe.d/99-gaming-input.conf`, `/etc/modules-load.d/cachy.conf` | Input polling + BBR module. |
| `/etc/modprobe.d/99-cachy-watchdog.conf` | Blacklists the unused hardware watchdogs (`iTCO_wdt`/`sp5100_tco`) — §3.3. |
| `/etc/modprobe.d/99-cachy-amdgpu.conf` | Modern `amdgpu` driver for GCN 1.0/2.x AMD cards (Vulkan/RADV); inert on non-AMD machines — §3.3. |
| `/etc/modprobe.d/99-cachy-nvidia.conf` | NVIDIA module options (§3.3): `DynamicPowerManagement=0x02` (Turing+ mobile idle power-down, together with `71-nvidia-runtime-pm.rules`, which the option needs; inert on older cards) + `InitializeSystemMemoryAllocations=0` (skip GPU-memory zeroing — performance over hardening, the project's codified stance; override with `=1` in a later modprobe.d file if you disagree). |
| `/etc/rc.local` (marked block) | §3.1b runtime tuning beyond sysctl.d/udev: THP knobs (`defrag=defer+madvise`, shrinker `max_ptes_none=409`) + PCI latency timers (sound cards 80, rest 20 — anti audio-gap, via `setpci`). Block is idempotent, file backed up + ledger-tracked. |
| `/etc/sudoers.d/cachy-void` | Narrow NOPASSWD grants for the updater user. |
| `/etc/sv/zramen/`, `/etc/sv/cachy-health/` | runit services (zram swap; post-boot health daemon). |
| `earlyoom` (runit service, enabled) | §3.2 memory-pressure guard — kills a leaking process *before* the swappiness=100+zram posture can livelock the box. Package defaults, no config. |
| `/etc/sv/cachy-void-update/` | Unattended-update timer service (§4.9; provisioned always, enabled only with `--with-schedule`). |
| `/var/log/cachy-health/`, `/var/log/cachy-void-update/` | Health daemon + scheduled-run logs (svlogd). |
| `/.cachy-snapshots/` | Pre-deploy btrfs snapshot subvol (§9.5; created only when the root is btrfs). |
| `/usr/local/bin/cachy-game` | Game launch wrapper — `gamemoderun`→`prime-run`→game (§3.4). |
| `/usr/local/bin/cachy-proton` | Per-user helper to install Proton-CachyOS into Steam (§3.4). |
| `/etc/xdg/MangoHud/MangoHud.conf` | Restrained default MangoHud overlay config (§3.4). |

---

## 6. Post-Install Configuration

### 6.1 Updater configuration — `/etc/cachy-void/updater.toml`

**`deploy.sh` generates this for you** with the defaults below (filling
`void_packages` from the detected checkout) and never overwrites it once it
exists — so on the automated path (§2) you only need to *review* the `[packages]`
allowlist. Create/edit it by hand only if you provisioned without `--void-packages`
or want different targets. The full default:

```toml
[paths]
void_packages = "/home/YOURUSER/void-packages"

[build]
jobs = 0            # 0 = nproc
min_free_gib = 30           # §7.5 pre-flight: refuse a KERNEL build with less
                            # free on the build filesystem (a kernel build tree
                            # alone reaches 20 GB).
min_free_userspace_gib = 5  # the same floor for ordinary package builds.
# Where the build chroot lives. Unset = <void-packages>/masterdir-<arch>.
# Point it at a roomier disk instead of keeping 30 GB free on your root:
#   cachy-void-update --build-space /mnt/somewhere   (validates first)
# Only the masterdir moves; the local package repo stays put, because it is
# named by absolute path in /etc/xbps.d and must not vanish on an unplug.
# masterdir = "/mnt/bigdisk/cachy-build"

[packages]
# The ONLY packages compiled locally. Seed set:
targets = ["linux-cachy", "mesa", "vulkan-loader", "SDL2",
           "pipewire", "wireplumber", "wine", "gamemode", "mangohud", "ffmpeg"]
# Never build these (bootstrap layer); comes from the upstream mirror:
blacklist = ["glibc", "musl", "gcc", "binutils", "xbps", "runit", "base-files"]

[services]
restart_skip = ["udevd", "dbus", "elogind"]

[kernel]
enable = true

[snapshot]
# §9.5 pre-deploy btrfs snapshot (a rollback net taken right before each deploy).
enable = "auto"          # "auto" = snapshot only when the subvol is btrfs (default);
                         #  true = require btrfs and ABORT the deploy if it isn't;
                         #  false = never snapshot.
subvol = "/"             # the subvolume to snapshot (your Void root).
dir    = "/.cachy-snapshots"   # where snapshots are stored (deploy.sh makes this subvol).
keep   = 5               # prune to the newest N; older pre-deploy snapshots are deleted.
```

The `[snapshot]` table is optional — omit it entirely and the defaults above apply
(`auto`/`/`/`/.cachy-snapshots`/`5`), so on an ext4 host it is a silent no-op.

### 6.2 BORE patch trust anchor — `bore.lock`

Before the first `linux-cachy` build, the BORE patch for your kernel series
must be **pinned** — a one-time human approval of its checksum. Most users
never see this step: the shipped `bore.lock` already pins the common series.
When yours isn't pinned, the updater says so instead of silently skipping the
kernel — `--status` reports it, and **the updater GUI shows a warning banner
with a "Pin BORE patch…" button**. The button fetches the patch for your
series from the upstream BORE repository, shows you exactly what it found
(commit, file, sha256, size), and writes the pin only when you approve in the
dialog. The same flow exists on the command line:

```bash
cachy-void-update --pin-bore            # review, then approve at the [y/N] prompt
cachy-void-update --pin-bore --dry-run  # preview only, writes nothing
```

The engine verifies every fetched patch against the pinned hash and refuses to
build on a mismatch; the *update pipeline* never edits the lockfile for you
(trust-on-first-use is a human act — the assisted pin just moves that act from
a hand-edited TOML file into a reviewed confirmation). Manual pinning still
works and remains the path for *replacing* an existing pin (e.g. after a
`HALT_HASH_MISMATCH`): edit `/usr/libexec/cachy-void-updater/bore.lock` — set
the per-series `file` + `sha256` (+ optional per-entry `commit`), stamp
`approved`. Locally-made pins survive redeploys (deploy.sh merges instead of
overwriting).

### 6.3 Kernel tracking state

`bootstrap.sh` seeds `/var/lib/cachy-void/kernel/kernel-state.json` for you. If
you provisioned manually, set at least `base_series` (e.g. `6.12`) and a
`known_good.kver` matching your current `uname -r`; leave `ported_version` low
(e.g. `0.0.0_0`) so the first commit builds `linux-cachy`.

### 6.4 Pre-deploy snapshots (btrfs) — `[snapshot]`

On a **btrfs** root, `deploy.sh` creates a dedicated `/.cachy-snapshots` subvol
and every `--commit` takes a read-only snapshot of your root *immediately before*
touching any package (§9.5). It is a convenience rollback net on top of the
always-converges recovery path (§9 / Recovery Runbook), never a replacement.

- Nothing to schedule — snapshots are taken inline by the updater, not by cron.
- Roll back a bad userland deploy by booting/selecting the pre-deploy snapshot
  (e.g. `grub-btrfs`, or `btrfs subvolume set-default <id> /` then reboot).
- Older snapshots are pruned to `keep` (default 5).
- **Converted to btrfs after your first deploy?** (The subvol only exists if the
  root was btrfs at deploy time.) Just re-run `deploy.sh` once — it detects btrfs
  and creates `/.cachy-snapshots`. Until it exists, a *forced* `enable = true`
  aborts the deploy (exit 54); the default `"auto"` simply skips snapshotting.

---

## 7. First Update

Preview the queue (read-only — safe any time):

```bash
/usr/libexec/cachy-void-updater/cachy_void_update.py --check --config /etc/cachy-void/updater.toml
```

Sync `void-packages` to upstream, then build + deploy:

```bash
# as the updater user
cachy() { /usr/libexec/cachy-void-updater/cachy_void_update.py --config /etc/cachy-void/updater.toml "$@"; }

cachy --sync            # Stage 1: rebase void-packages onto upstream master
cachy --commit --yes    # Stages 3-4: build the queue, deploy, stage the kernel
```

If `linux-cachy` was built, the updater stages it for a **one-shot trial boot**
(the default stays pinned to your known-good kernel) and prints a reboot notice.
Reboot when convenient; a panic/hang simply returns to the known-good kernel.

---

## 8. Command Reference

All actions take `--config PATH` (default `/etc/cachy-void/updater.toml`) and are
mutually exclusive:

| Action | Meaning |
|---|---|
| `--sync` | Rebase `void-packages` onto upstream `master`, rolling back on conflict. |
| `--check` | Compute and print the build/deploy queue. Read-only. |
| `--commit` | Build the queue, deploy it, run the G2 config gate, and stage a queued kernel. |
| `--rollback` | Re-pin the GRUB default to the known-good kernel. |
| `--health-daemon` | Run the post-boot health watchdog loop (used by the `cachy-health` service). |

Modifiers: `--dry-run` (plan only), `--yes` (unattended, no confirmation prompt).

The `cachy-health` runit service runs the daemon automatically after boot; on a
virtualized/WSL host it detects the sandbox, logs metrics, and makes no
supervisor or GRUB changes.

---

## 9. Change Ledger, Rollback & Clean Teardown

Every change `deploy.sh` makes is recorded in a tagged, timestamped ledger **on
the target system**: `/var/lib/cachy-void/deploy.manifest`. Paths in the ledger
are logical in-Void paths, so the same ledger drives rollbacks both live and
from a rescue distro (§11). Pre-existing files are backed up once and restored
on rollback.

```bash
sudo ./deploy.sh --log                                         # inspect the ledger
sudo ./deploy.sh --uninstall                                   # revert everything
sudo ./deploy.sh --uninstall-tag test                          # revert one tag only
sudo ./deploy.sh --uninstall-item /etc/sysctl.d/99-cachy-gaming.conf   # one item
```

**Tag discipline (recommended):** tag every run by purpose — `--tag core` for
the shared baseline (zram, sysctl, engine), `--tag test` for experiment-only
changes, `--tag opt` for keepers. Ending an experiment phase is then one
command: `--uninstall-tag test` removes the scars and leaves the benefits.

**What the ledger does not cover** (each has its own reversal path):

- *Packages the updater rebuilt/took over* — revert any package to the upstream
  mirror binary: `sudo xbps-install -f <pkg>` after removing (or commenting)
  `/etc/xbps.d/00-cachy-overlay.conf`. Check a package's origin with
  `xbps-query -p repository <pkg>`.
- *The custom kernel* — `sudo xbps-remove linux-cachy linux-cachy-headers`,
  clean stale kernels with `vkpurge list` / `vkpurge rm <ver>`, and make sure
  your bootloader points at a stock kernel first.
- *Build litter* — the `void-packages` checkout accumulates gigabytes in
  `hostdir/` (binpkgs, ccache, sources) and `masterdir*/`. Remove those dirs
  (or the whole checkout) when done testing; they are pure cache.
- *Updater state/logs* — `/var/lib/cachy-void/` and
  `~/.local/state/cachy-void/` are removed by the full `--uninstall`; delete
  the log dir manually if you only rolled back a tag.

Runtime kernel parameters applied via sysctl persist until the next reboot.

---

## 10. Notes on Virtualized / WSL2 Hosts

Hardware-level components (the custom kernel, physical udev, GRUB one-shot
boot-testing) cannot be exercised without real hardware and a real runit PID 1.
On WSL2/virtualized profiles `deploy.sh` auto-enables `--simulate` and the health
daemon degrades to logging-only, so the software engine, compiler pipeline, and
script logic can be validated safely, but kernel staging is a no-op there.

---

## 11. Offline Recovery from a Rescue Distro (dual-boot)

If the Void install will not boot (or is simply offline), every ledger
operation works from a second distro on the same machine — e.g. a dual-boot
Debian reachable over SSH. `--root` maps all logical paths onto the mounted
tree; the ledger read is the *same file* the live system wrote.

```bash
# as root on the rescue distro:
mount /dev/sdXN /mnt/void                    # the Void root partition
git clone https://github.com/Tubifix77/cachy-void.git && cd cachy-void
./deploy.sh --root /mnt/void --log           # what has Cachy-Void changed?
./deploy.sh --root /mnt/void --uninstall-tag test    # targeted rollback
./deploy.sh --root /mnt/void --uninstall     # or: full revert to stock
umount /mnt/void
```

Notes and limits:

- **Package operations are skipped offline** (the rescue distro has no `xbps`).
  Handle packages from a chroot instead:

  ```bash
  for d in dev proc sys; do mount --rbind /$d /mnt/void/$d; done
  cp /etc/resolv.conf /mnt/void/etc/           # only needed for installs
  chroot /mnt/void xbps-remove -y linux-cachy  # Void's own xbps runs inside
  ```

- **Unbootable kernel:** boot the previous kernel from your boot menu. On a
  setup where another distro's GRUB loads Void via `vmlinuz-current`-style
  symlinks, re-point the symlink on the mounted tree:
  `ln -sf vmlinuz-<good-ver> /mnt/void/boot/vmlinuz-current` (same for the
  initramfs), then reboot.
- **DKMS collateral after kernel-package surgery:** removing a kernel package
  whose *release string* is shared with another installed kernel (the very
  collision the `-cachy` suffix exists to prevent) runs the pre-remove dkms
  hook for the shared release — deleting driver modules (e.g. nvidia) for the
  *surviving* kernel too, while the running session keeps its in-memory copy
  and hides the damage. After any same-version kernel remove/reinstall, verify
  `ls /var/lib/dkms/` and rebuild if empty:
  `sudo xbps-reconfigure -f nvidia470-dkms && sudo xbps-reconfigure -f linux6.12`
  (the second regenerates the initramfs). Never reboot before checking.
- **Pure inspection without any risk of writes:** even `mount -o ro` can replay
  an ext4 journal. To only *read* a possibly-dirty Void partition, use
  `debugfs -R 'cat /etc/os-release' /dev/sdXN` (from `e2fsprogs`) — it never
  mounts and never writes.
- Offline service enablement links into `/etc/runit/runsvdir/default/` (the
  handbook's path for a system that is not booted); it takes effect on the next
  Void boot.

---

## 12. Gaming-Desktop Prerequisites (Steam / Proton, multilib)

Cachy-Void is a performance overlay, not a desktop installer — but Steam and
Proton are 32-bit at the entry point and will not launch without Void's
**multilib** repos and the matching **32-bit** GL/Vulkan libraries. This is the
*install*-side counterpart to invariant **I6** (which forbids cross-building i686
with `x86-64-v*` on the *build* side): here you install upstream 32-bit binaries,
you never compile them.

> All package names below were verified against the live Void repos
> (`xbps-query -R`). Do **not** substitute names from memory or from AI chat
> logs — the `<name>-32bit` convention is real (`mesa-dri-32bit`), and at least
> one name is case-sensitive (`MangoHud-32bit`, capital M-H). See
> [the game-devices-udev lesson](architecture.md).

> **Steps 1–3 are done for you by `deploy.sh` (§3.4 of the spec).** The gaming
> stage enables the multilib repository and installs the 32-bit driver libraries
> for the *detected* GPU, plus the GL dispatch and Vulkan loader that no driver
> package pulls on its own. This section is therefore a reference — read it if you
> passed **`--no-multilib`**, if you want to check what landed, or if you are
> setting a machine up by hand. Re-running `deploy.sh` is also a valid fix: the
> step is idempotent and says "multilib repository already enabled".

**1. Enable the multilib repositories** (automatic; manual equivalent as root):

```bash
sudo xbps-install -Sy void-repo-multilib void-repo-multilib-nonfree
sudo xbps-install -S          # refresh the package index
```

`void-repo-nonfree` (for the NVIDIA driver and Steam) is usually already enabled;
add it the same way if not. `deploy.sh` adds the `-nonfree` multilib twin only if
your host already uses nonfree — it matches your posture instead of imposing one.

**2. Install the 32-bit graphics stack** (automatic):

```bash
sudo xbps-install -Sy mesa-dri-32bit libglvnd-32bit vulkan-loader-32bit
```

`libglvnd-32bit` and `vulkan-loader-32bit` are **not** dependencies of any driver
package (verified), and 32-bit DXVK fails at Vulkan init without the loader — so
`deploy.sh` installs both regardless of which GPU you have.

**3. Install the 32-bit NVIDIA libraries matching your *installed* driver series**
(automatic — `deploy.sh` derives the series from the driver package you already
have). The 32-bit libs must be the **same series** as your 64-bit driver:

| Your 64-bit driver | 32-bit package |
|---|---|
| Current (`nvidia`) | `nvidia-libs-32bit` |
| 470 legacy — Kepler, e.g. GT 730M (`nvidia470`) | `nvidia470-libs-32bit` |
| 390 legacy — Fermi (`nvidia390`) | `nvidia390-libs-32bit` |

```bash
# example for the 470-legacy testbed:
sudo xbps-install -Sy nvidia470-libs-32bit
```

On AMD/Intel the `mesa-dri-32bit` + `vulkan-loader-32bit` from step 2 is all you
need — there is no vendor 32-bit package.

**4. Steam, Proton overlay, and the HUD** (all optional):

```bash
sudo xbps-install -Sy steam            # from void-repo-nonfree
sudo xbps-install -Sy MangoHud MangoHud-32bit   # HUD, needs both ABIs
```

Notes:

- **PipeWire has no runit service on Void** — it starts as a user-session/DBus
  service. Do not add a `pipewire` runit service.
- **NVIDIA KMS:** `options nvidia-drm modeset=1` in `/etc/modprobe.d/` gives the
  smoothest experience and is safe on all supported series. The additional
  `fbdev=1` is **modern-driver-only** — do **not** set it on the 470/390 legacy
  drivers.
- Wayland is impractical on the 470/390 legacy stack; use X11 (any lightweight DE
  — LXQt/Openbox are fine). The DE stays your choice; Cachy-Void never locks one in.

### 12.1 Launching games — the `cachy-game` wrapper (§3.4)

`deploy.sh` installs `gamemode`, `MangoHud`, `gamescope` + `vkBasalt` (optional —
they need a working Vulkan driver), and a launch wrapper
`/usr/local/bin/cachy-game` that composes the per-game runtime optimisations:

```
cachy-game = gamemoderun  ->  prime-run  ->  [gamescope --]  ->  <your game>
```

i.e. it runs the game under **Feral GameMode** (performance CPU governor, GPU
perf mode, nice/ionice for the game's lifetime) and, on an Optimus laptop, on the
**discrete GPU** via the NVIDIA PRIME offload. Any missing piece is skipped, so it
is also correct on a desktop dGPU.

- **Steam** — set the per-title launch option to:
  ```
  cachy-game %command%
  ```
- **With the performance overlay** (MangoHud, FPS/frametime/temps):
  ```
  CACHY_HUD=1 cachy-game %command%
  ```
  Toggle the overlay in-game with **Shift_R + F12**. Tune it by editing
  `~/.config/MangoHud/MangoHud.conf`.

  **Proton / Steam-Runtime games:** these run inside a pressure-vessel container
  that does **not** expose the host's `/etc/xdg`, so a system-wide MangoHud config
  can't reach them — only `$HOME` is bind-mounted in. `cachy-game` handles this by
  seeding `~/.config/MangoHud/MangoHud.conf` from the system profile on first use
  (it never overwrites a config you already have). If you edit the system default
  later and want Proton games to pick it up, delete `~/.config/MangoHud/MangoHud.conf`
  and launch once more to re-seed.

  **Legacy NVIDIA Optimus note:** on an Optimus laptop with the ≤ 470 driver
  (e.g. Kepler GT 730M), the discrete GPU's load/power/temp counters are not
  reliably exposed via NVML during PRIME offload — even `nvidia-smi` struggles —
  so a GPU panel would read a misleading **0% while a game renders**. `deploy.sh`
  auto-detects this and installs the **minimal** MangoHud profile: it keeps the
  accurate **fps/frametime** (swapchain-based, unaffected) and CPU stats, and
  omits the GPU sensors. Override with `--hud-profile full` if your setup does
  report GPU load correctly. (Every other machine gets the full HUD.)
- **With gamescope** (Valve's micro-compositor: frame limiting, FSR upscaling,
  isolation from desktop-compositor jank):
  ```
  CACHY_GS=1 CACHY_GS_OPTS="-W 1920 -H 1080 -r 60 -f" cachy-game %command%
  ```
  Extra flags go in `CACHY_GS_OPTS` (see `gamescope --help`). Skipped silently
  when gamescope isn't installed.
- **With vkBasalt** (Vulkan post-processing; its CAS sharpening pairs well with
  FSR upscaling): `CACHY_VKB=1 cachy-game %command%`. Inert when not installed.
  `deploy.sh` ships a restrained default (`/etc/vkBasalt.conf`, CAS only,
  sharpness 0.4) — vkBasalt does nothing at all without *some* config file
  present, so this isn't cosmetic. Tune it, or your own per-game copy at
  `~/.config/vkBasalt/vkBasalt.conf` (auto-seeded on first `CACHY_VKB=1` use).
- **From a shell** — `cachy-game ./mygame` (or `CACHY_HUD=1 cachy-game …`).

GameMode needs no runit service (it is D-Bus activated) — but its CPU-governor
switch **does** need your user in the **`gamemode` group**: the daemon applies
governors via `pkexec` + a polkit rule that only authorizes that group (Void ships
the rule and creates the group, but adds nobody to it — without membership the
switch silently does nothing). `deploy.sh` adds the `--user` for you; verify with
`id -nG | grep gamemode`, and confirm end-to-end by watching
`/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor` flip to `performance`
while a `cachy-game`-launched game runs. All three overlays (HUD, gamescope, vkBasalt) are
**off by default** — the wrapper is invisible unless asked. One honest caveat:
gamescope is unreliable on the legacy nvidia470/390 drivers, which is exactly why
it is an opt-in toggle rather than part of the base composition — on a legacy
Optimus box, simply don't set `CACHY_GS`. **The precise failure, confirmed live**
(nvidia470, GT 730M): gamescope selects the GPU correctly, then
`vkCreateDevice failed (VkResult: -7)` — the driver's Vulkan implementation
lacks DRM format-modifier support, which gamescope's buffer-sharing pipeline
requires. It's a **clean** failure (a caught `abort()`, no hang, no X-session
impact, no lingering processes) — safe to try, just won't render on this class
of hardware. `vkcube`/`glxgears` plain, MangoHud, and vkBasalt all render fine
on the same GPU — this is specifically a gamescope↔legacy-driver gap.

### 12.2 Proton-CachyOS — the `cachy-proton` helper (§3.4)

For better game compatibility, install CachyOS's own Proton fork. Run as **your
normal user** (it is per-user Steam state, never root):

```bash
cachy-proton            # download + install the latest Proton-CachyOS
cachy-proton --list     # show installed versions
cachy-proton --force    # reinstall / re-pull the latest
```

It auto-selects the right build for your CPU (baseline `x86_64` on older CPUs,
`x86_64_v3` on Haswell+), verifies the release checksum before extracting, and
drops it into `~/.steam/root/compatibilitytools.d/`. Then **fully restart Steam**
and, per game, *Properties → Compatibility → Force a specific Steam Play tool →
Proton-CachyOS …*. Pair it with `cachy-game %command%` for gamemode + the GPU
offload. `GE-Proton` is a fine alternative if you prefer it — install it by hand
the same way (drop it in the same directory).

---

## 13. Multi-Boot: Give Void the Bootloader (opt-in)

The updater's **one-shot kernel boot-testing** (§8.6) needs Void to own a
`grubenv`-writable GRUB with `GRUB_DEFAULT=saved`. On a multi-boot machine where
*another* distro owns GRUB (e.g. Debian loading Void via a hand-added
`40_custom` entry), the updater cannot stage a trial kernel and safely **skips**
staging — the kernel builds and deploys, but you pick it manually from the other
distro's menu. That is a supported, deliberate fallback, not a failure.

If you would rather have Void drive the bootloader (enabling one-shot staging),
you can hand it over **without reinstalling** anything:

```bash
# 1. See the current UEFI boot entries and their order:
sudo efibootmgr

# 2. Reorder so Void's entry boots first (use the hex IDs from step 1;
#    put Void first, keep the rest as fallbacks):
sudo efibootmgr -o 0001,0000,2001      # example: Void=0001, other=0000, ...

# 3. Let Void's GRUB discover the other OSes, then regenerate its config:
sudo xbps-install -Sy os-prober grub
#    os-prober is off by default on modern GRUB — enable it:
echo 'GRUB_DISABLE_OS_PROBER=false' | sudo tee -a /etc/default/grub
sudo grub-mkconfig -o /boot/grub/grub.cfg
```

Then run `deploy.sh --with-grub` (§4) so Void's GRUB gets `GRUB_DEFAULT=saved`,
and the updater's one-shot staging becomes available.

> **Trade-off:** whichever distro owns GRUB must regenerate it after the *other*
> distro's kernel updates. Leaving GRUB with the distro you update most (or the
> one you treat as the recovery escape hatch) is a perfectly valid choice — the
> updater degrades gracefully either way.

`deploy.sh --with-grub` also keeps the other-OS entries across its `grub-mkconfig`
run: if `os-prober` is installed it sets `GRUB_DISABLE_OS_PROBER=false` for you
(and warns if `os-prober` is missing). And note that `GRUB_DEFAULT` is set to
`saved` — after the first `grub-set-default`/boot, "default" becomes the
last/pinned choice rather than a fixed menu index; set your preferred default with
`sudo grub-set-default 'Windows Boot Manager…'` if you want another OS to lead.

> ### ⚠️ Secure Boot + NVIDIA (Windows 11 dual-boot)
> A machine that also boots **Windows 11** very likely had **Secure Boot enabled**.
> Void's NVIDIA driver is a **DKMS-built, unsigned kernel module** — with Secure
> Boot **on**, the kernel refuses to load it, so after installing `nvidia` (or
> booting `linux-cachy`) you get **no GPU driver** (black screen / nouveau
> fallback). Cachy-Void does **not** sign modules or enroll a MOK. Before relying
> on the NVIDIA driver, either **disable Secure Boot** for the Linux entry in
> firmware, **or** sign the modules and MOK-enroll the key yourself. (This is
> firmware/OS policy, not something the installer can safely automate.)

> ### First-time one-shot kernel staging
> On a box where **Void owns a `grubenv`-writable GRUB** (this section), the
> updater's §8.6 one-shot staging becomes **active** for the first time: `--commit`
> builds `linux-cachy`, pins the GRUB default to your known-good kernel, and arms a
> **one-shot** trial boot of the new kernel (it never auto-reboots). After a healthy
> boot the §8.7 health daemon promotes it; a bad boot falls back to the pinned
> known-good on the next reboot. If GRUB staging can't run for any reason the deploy
> is still intact — you just pick the kernel from the menu manually.

---

## 14. Desktop Branding — the `void-tactical` look (opt-in)

Cachy-Void ships an **optional** low-key desktop identity (the design spec is
[`branding.md`](branding.md)): matte obsidian + one green accent, a schematic
wallpaper, a thin top bar, a flat Plank dock, Rofi, Conky telemetry, and Picom
shadows. It is opt-in and fully reversible — a Cachy-Void that leaves no scars.

**It brands the desktops you actually have.** `cachy-de-detect` reports every
desktop on the machine and what can be done for it:

```bash
cachy-de-detect --summary
```

```
  lxqt       LXQt                   branded by the 'lxqt' applier — RUNNING NOW
  plasma     KDE Plasma             branded by the 'plasma' applier
  openbox    Openbox (bare session) branded by the 'lxqt' applier
  xfce       Xfce                   branded by the 'xfce' applier
```

If exactly one desktop can be branded, `deploy.sh` brands it and does not ask. If
there is more than one it asks which — and a non-interactive install picks the
session that is running rather than guessing. The answer is recorded in
`/etc/cachy-void/branding-targets`; override it at any time with
`--brand-de lxqt,plasma,xfce` (also `all` / `none`) at install time, or per run:

```bash
cachy-branding --desktop plasma     # or --de; "auto" means resolve normally
```

**See what it would do, without doing it:**

```bash
cachy-branding --dry-run
```

That prints which desktops were found, which appliers would run, and — usefully
when something looks wrong — *where the decision came from* (the flag, the
install-time record, or the detector). It writes nothing, needs no assets and no
session, and unlike a real run it is allowed as root, so it works inside a
container. That is what makes the dispatch logic testable without a desktop.

A desktop with no applier of its own is **not** a failure: it still gets every
integration-free asset (Kvantum skin, icons, wallpaper, terminal scheme, login
screen), and `cachy-branding` tells you where those landed so you can point that
desktop's own appearance settings at them — the palette inline, plus the actual
paths to the icon theme, Kvantum theme, wallpapers and terminal scheme on your
machine, and a link to the palette table. Standalone window managers (i3, sway,
dwm) get the same list, with the note that they are skipped on purpose — see
[`rejected-ideas.md`](rejected-ideas.md).

**1. Install the toolkit** (as root — packages + assets + the applier):

```bash
sudo ./deploy.sh --with-branding --user "$USER" --void-packages ~/void-packages
```

**2. Apply the look** (as your **normal user** — LXQt config is per-user):

```bash
cachy-branding          # apply the void-tactical desktop
# then log out and back in once so every app picks up the Kvantum style + env
```

What it composes (all in the branding palette, all backed up first):

- **Kvantum** widget skin (fork of KvArcDark, recoloured) + LXQt panel theme
- **Papirus-Dark** icons with **grey** folders
- **openbox** dark titlebars (green active border)
- a thin **top panel** (menu/tray/clock) + a flat **Plank** dock (launchers, dodges maximized windows)
- **Picom** matte shadows, **Rofi** launcher on **Super+Space**, **Conky** text telemetry
- the flagship **`cachy-void-official`** wallpaper (4-take set in `assets/wallpapers/`)

**Revert** everything:

```bash
cachy-branding --remove   # restores your pre-branding config from backups
```

Notes:

- **LXQt/X11 only.** On a non-LXQt session `cachy-branding` warns and still writes
  the config, but the desktop pieces (panel/Plank/Conky) assume LXQt + openbox + X11.
- Grey folders use `papirus-folders`, which edits the system icon theme (needs
  `sudo`); if unavailable the folders stay blue and everything else still applies.
- Conky auto-detects the network interface and CPU-temp sensor for this host.

---

### 14.1 The bare "Openbox" session

Installing LXQt also registers a plain **Openbox** entry in the login screen — a
byproduct of LXQt using openbox as its window manager, not a desktop you chose.
Stock openbox draws *nothing* there (no panel, no wallpaper), so branding finishes
it rather than leaving a black screen (`branding.md` §5.9). Because a bare window
manager never reads `/etc/xdg/autostart`, the session must start explicitly what a
desktop provides invisibly — `cachy-branding` writes an autostart that launches:

| Piece | Why it must be listed |
|---|---|
| `xsettingsd` | Serves the icon/GTK theme. Without it Qt and GTK apps resolve **no** icon theme and tray icons render blank. |
| `pipewire` | **Without it the session has no audio at all** (`pactl` → "Connection refused"). Starting `pipewire` alone brings up wireplumber, exactly as LXQt's XDG entry does. |
| polkit agent, notification daemon | Otherwise GUI privilege prompts fail silently and notifications go nowhere. |
| `tint2` | Taskbar + system tray + clock — without a taskbar a launched window can hide behind another. |
| `nm-tray`, `pasystray`, `udiskie`, `cbatticon` | Network, volume, removable media, battery — the tray LXQt gets from panel plugins. The battery one starts only where a battery exists. |
| `feh`, `picom`, `conky` | Wallpaper, compositor, telemetry. |

`deploy.sh --with-branding` installs these (all optional — a missing one costs its
icon, never the session). Nothing here runs under LXQt, which has its own panel
plugins and XDG autostart.

---

### 14.2 KDE Plasma

Plasma is branded by `cachy-branding-plasma`, which `cachy-branding` calls for you
when `plasma` is one of your targets. It sets the colour scheme (one `.colors`
file recolours every Qt/KDE app including titlebars), points Plasma at the same
Kvantum skin and Luv-Void icons LXQt uses, gives Konsole the *exact* palette
qterminal has, and sets a screen-sized wallpaper render.

It deliberately leaves the panel, dock, compositor and launcher alone — Plasma
provides those itself and does it well, which is why this applier is the smallest
in the project (`branding.md` §5.12).

**One thing needs a Plasma session to finish.** The wallpaper lives in a config
only `plasmashell` may write, so if you apply the branding from another session
(say, from LXQt), the applier leaves a one-shot autostart entry that re-runs
itself at your first Plasma login and then deletes itself. You do not have to do
anything; the first login just finishes the job. To apply it by hand instead:

```bash
cachy-branding-plasma
```

**Two packages Plasma will not pull for you, and why it matters on Void.**
`kf6-kded` and `kscreen` are not hard dependencies of `plasma-desktop`, and
without them Plasma comes up missing a whole family of behaviour that most people
assume is the desktop itself: remembering which displays are on, applying your
keyboard layout, auto-mounting USB sticks, touchpad settings, notifications. They
all live in `kded6` modules.

Worse, `kf6-kded` ships exactly one thing that starts that daemon at session
start — `/usr/lib/systemd/user/plasma-kded6.service`. Void has no systemd, and
nothing in Plasma's X11 startup path launches `kded6` itself, so even with the
package installed the daemon never runs. The symptom is not obvious: a laptop
sitting with the **lid closed** keeps its internal panel lit and stretches the
desktop across a screen nobody can see, with the panel stranded on the invisible
half.

The same is true of **`ksystemstats`**, the sensor daemon: it ships *only* a
systemd user unit and has no D-Bus activation at all, so on Void it can never
start by itself — and without it every system-monitor widget renders empty,
Plasma's own and third-party ones alike.

`cachy-branding-plasma` handles both halves — it says so plainly if either
package is missing, and it installs a small `OnlyShowIn=KDE;` autostart entry that
starts `kded6` and `ksystemstats`, because on Void nothing else will. (The list
came from checking every `plasma-*.service` in `/usr/lib/systemd/user` against what
was actually running.) (This is the same job the
Openbox applier does when it starts pipewire and a polkit agent: cover what the
environment does not provide.) After that, KScreen remembers your layout in
`~/.local/share/kscreen/`, keyed to the set of connected outputs, so a closed lid
with a TV attached stays a single-screen setup across logins.

Note that **powerdevil is not the culprit** here, and does not need changing: it
suppresses the lid action outright while an external monitor is present, so
closing the lid will not suspend a machine that is driving a TV.

**Pick the right session at login.** Plasma 6 is Wayland-first, so installing
`plasma-workspace-x11` alongside it means your login screen offers both
**Plasma (Wayland)** and **Plasma (X11)**. On a legacy NVIDIA box (driver 470 or
older, like the Optimus testbed) choose **Plasma (X11)**: KWin's Wayland session
needs GBM, which those drivers do not provide, so the Wayland entry will not come
up. The applier detects that driver and says so when it runs, because a black
screen on first login reads as "installing a desktop broke my machine" when it is
really just the wrong entry in a menu.

Reverting is `cachy-branding --remove` (which reverts every branded desktop), or
`cachy-branding-plasma --remove` for Plasma alone.

---

### 14.3 Xfce

Xfce is branded by `cachy-branding-xfce`, which `cachy-branding` calls for you
when `xfce` is one of your targets. It is the smallest applier in the project
(`branding.md` §5.13), because Xfce already provides nearly everything — panel,
window manager, desktop, file manager, terminal, notifications, power management
— so the applier points Xfce's own machinery at the palette and stops. Through
xfconf it sets the GTK theme, icon theme and fonts (the `xsettings` channel), the
xfwm4 window decorations, the panel colour and a per-monitor wallpaper rendered
to your screen size, and it gives xfce4-terminal the *exact* palette qterminal
and Konsole have. The titlebars come free: Arc-Dark, the GTK theme the shared
half already selects, ships its own `xfwm4/` decoration set, so naming the same
theme for xfwm4 dresses them without a single bitmap being authored. (Without
`arc-theme` the widgets fall back to Adwaita-dark and the titlebars stay stock;
the applier says so rather than pretending.) Changes apply live — xfconf notifies
its listeners — so nothing is killed; the one exception is an `xfce4-panel -r`
reload at the end, because the panel caches icons and colour at startup.

It is also the only applier that **edits the panel layout**, because the owner
put Xfce beside LXQt on a real screen and asked for it: the workspace switcher
and the username button go, the dock loses its separators, the menu button
becomes the Cachy-Void mark with no label, the updater joins the dock, both bars
are locked, the active window's underline is repainted from Arc's blue to the
accent, and the desktop icons are cleared (they collided with the panel). The
tray gets a volume applet and removable-media handling (`pasystray`, `udiskie`)
because Xfce's panel has no plugin for either — the same job the Openbox applier
does when it supplies audio and polkit. Everything else stays Xfce's: Thunar,
the notification daemon, the power manager, the session.

**It needs a live Xfce session to finish.** Xfce configuration is xfconf, and
the daemon that owns it holds channel state in memory and writes it out, so
editing the XML by hand races a writer that will win. Run the applier inside
Xfce and every property lands and reads back at once. From another session it
writes what it can (terminal scheme, icon aliases, autostarts) and arms a
one-shot autostart that finishes the rest at your first Xfce login, then deletes
itself — the same pattern as Plasma's wallpaper. To apply by hand:

```bash
cachy-branding-xfce
```

**Two things only a real login could show, both handled.** XDG autostart fires
the updater's tray icon at the same moment as the panel that *provides* the
tray; losing that race used to mean no icon for the whole session, so the tray
now waits for one (LXQt and Plasma had simply been winning by luck). And Xfce
restores its own display layout at every login, discarding a transient `xrandr`
— on a laptop driving a TV with the lid closed that puts the whole desktop on
the panel nobody can see. Persist the layout in Xfce's own display settings; it
is box-local configuration, and deliberately not the applier's business.

Reverting is `cachy-branding --remove` (every branded desktop), or
`cachy-branding-xfce --remove` for Xfce alone: it resets only the xfconf
properties it set, restores your `terminalrc` from its backup, removes its
autostarts and icon aliases, and leaves the shared half's `gtk.css` block (which
tints Plank's dot) exactly as it was.

---

### 14.4 Trying another desktop without committing (`cachy-de-trial`)

Installing a second desktop is easy; *removing* it later is not, because nothing
records what "KDE" actually was on your machine — `xbps` pulls in packages you
never named, the desktop writes into your home, and it adds session entries your
login screen then offers forever.

`cachy-de-trial` records it, so the experiment stays an experiment:

```bash
sudo cachy-de-trial begin plasma
sudo xbps-install -Sy plasma-desktop plasma-workspace-x11 plasma-nm konsole \
                      kf6-kded kscreen
sudo cachy-de-trial diff
```

`begin` takes the before-picture (every installed package, the manually-installed
set, session entries, runit services, alternatives, and your home's config dirs)
and, on btrfs, a read-only snapshot alongside the ones `deploy.sh` and the updater
take. `diff` then tells you exactly what changed at any point:

```
  packages added   : 163
  packages removed : 0
  sessions added   : 2
  services added   : 0
  home entries new : 0 (user boas)

  explicitly installed (4) — what rollback removes by name:
    konsole
    plasma-desktop
    plasma-nm
    plasma-workspace-x11
```

Then decide:

```bash
sudo cachy-de-trial keep        # it works — close the trial, keep the desktop
sudo cachy-de-trial rollback    # it does not — put the system back
```

**Rollback is deliberately conservative.** It removes the packages you explicitly
installed, then sweeps up their leftover dependencies **only from within the set
this trial added** — a plain `xbps-remove -o` could take unrelated orphans, so it
is not used. Anything that existed before the trial is never touched, nothing is
downgraded, and nothing in your home is deleted: new config dirs are *moved* into
the trial's `quarantine/` directory, so a mistake costs you a `mv`, not data. It
recomputes everything from live package state rather than trusting the record, and
it prints the full plan before asking for confirmation (`--yes` to skip).

**One caveat worth knowing.** "New home entries" means everything that appeared
in `~/.config` and `~/.local/share` since the trial opened — so if you did other
things during the window (applied the branding, for instance), those land in the
list too. The rollback plan prints them by name before asking, and
`--keep-home` skips the home step entirely:

```bash
sudo cachy-de-trial rollback --keep-home
```

`keep` closes the trial but keeps the record — `sudo cachy-de-trial rollback
--trial <dir>` still works weeks later. `sudo cachy-de-trial list` shows every
trial and whether it is open, kept, or rolled back.

Note this tool is **not** part of the updater's narrow sudo grant (§4.1 of
`architecture.md`) and must never be added to it: it is a hands-on maintenance
tool you run as root deliberately, exactly like `deploy.sh`.

---

## 15. Network: the WiFi picker & the `dhcpcd` swap (opt-in)

Void ships **no network GUI**. On a laptop that roams between networks that's the piece
you miss most, so `--with-networkmanager` installs one:

```bash
sudo ./deploy.sh --with-networkmanager --user "$USER" --void-packages ~/void-packages
```

It installs **NetworkManager + `nm-tray`**, enables the `NetworkManager` runit service,
and **disables `dhcpcd`**. Expect the connection to blip while the stack swaps.

### Why it replaces `dhcpcd`

Not policy — plumbing. NetworkManager has its **own built-in DHCP client**, so if
`dhcpcd` keeps running too, both daemons manage the same interfaces: two DHCP leases,
both rewriting `/etc/resolv.conf`, routes overwriting each other, links flapping. One
of them has to own IP configuration.

Worth stating plainly: swapping the network stack is **ordinary system configuration,
not a philosophy violation**. Cachy-Void's invariants are *build*-scoped (they govern
how packages are compiled and that runit stays PID 1); NetworkManager is a stock Void
binary running under runit, so installing it is the blessed path like any other package.

The useful reframe: on stock Void, WiFi is `dhcpcd` **+ `wpa_supplicant`**, and the part
with no GUI is **`wpa_supplicant`**. NetworkManager is a *full* stack — it does both
association and IP config — which is why it wants `dhcpcd` out of the way.

### Why NetworkManager is the shipped default

Because it's what every mainstream distro ships, and that's precisely *why* the awkward
real-world cases work: **captive portals** (hotel "sign in here" pages), enterprise
**802.1X/eduroam**, VPN integration, roaming between saved networks, and mobile
broadband. It's also why the tray-applet ecosystem exists at all. For a laptop that
travels, that compatibility is the whole point.

### Alternatives (your choice — none of these are shipped)

If you're on an **ethernet desktop** and would rather not swap your stack, don't use the
flag; pick one of these by hand instead:

| Option | Keeps `dhcpcd`? | Notes |
|---|---|---|
| `wpa_gui` | **Yes** — changes nothing else | Qt front-end to the `wpa_supplicant` you already run. Functional, but crude and dated. |
| **`iwd` + `iwgtk`** | **Yes** | `iwd` replaces `wpa_supplicant`, *not* `dhcpcd` — set `EnableNetworkConfiguration=false` in `/etc/iwd/main.conf` so `dhcpcd` keeps doing IP. Light, with a small GTK tray picker; thinner on captive portals / enterprise WiFi. |
| `connman` + `cmst` | No (own DHCP) | The same kind of stack swap as NM but lighter. `cmst` is Qt, so it themes with Kvantum (`connman-gtk` / `connman-ui` also exist). |

All of these are stock Void packages — `iwd`, `iwgtk`, `connman`, `cmst`, `wpa_gui` — so
picking one is a plain `xbps-install`, no different in kind from the flag's own choice.

You can also make the two **coexist** by restricting each to its own interfaces —
`denyinterfaces wlan0` in `/etc/dhcpcd.conf` plus `unmanaged-devices=...` in
`/etc/NetworkManager/NetworkManager.conf`, so `dhcpcd` owns ethernet and NM owns WiFi.
It works, but it's two daemons and more ways to break subtly; deliberately not a default.

### Reverting the stack

```bash
sudo rm -f /var/service/NetworkManager     # stop NM owning the network
sudo ln -s /etc/sv/dhcpcd /var/service/    # hand it back to dhcpcd
```

**`--uninstall` restores the stack for you.** The `dhcpcd` disable is a recorded ledger
change (type `SVCOFF`), so a teardown reverses it: because the ledger replays in reverse,
`--uninstall` disables **NetworkManager first** and *then* re-enables `dhcpcd` — never
both at once, and never neither. If `/etc/sv/dhcpcd` has since been removed (you
uninstalled the package yourself), it says so instead of leaving a dangling link.

**DNS handover (`resolv.conf`).** NetworkManager's default `rc-manager` is `symlink`
mode, which **refuses to touch a pre-existing regular `/etc/resolv.conf`** — and dhcpcd
leaves exactly such a file behind. Untreated, the machine silently stays on dhcpcd's
*last* nameserver forever: fine on the network where you switched, dead on the next one
(discovered on the reference laptop, which came home from vacation still pointing at the
hotel's DNS while NM knew the right server all along). The flag therefore installs
`/etc/NetworkManager/conf.d/10-cachy-dns.conf` (`rc-manager=file`, so NM rewrites
`resolv.conf` on every connection change — what a roaming laptop needs) and retires a
dhcpcd-generated `resolv.conf` (backed up) so NM takes over immediately.

### Two tray-icon gotchas

- **Use `nm-tray`, not `nm-applet`.** nm-applet (GNOME's) renders its **own** icon and
  hands the tray a finished pixmap — its D-Bus `IconName` is empty and it never reads the
  icon theme — so on a dark panel it's near-invisible and **no** theme fix can change it.
  `nm-tray` is Qt and draws from the icon theme, so it inherits the branding
  ([`branding.md`](branding.md) §5.5b).
- **Don't add an autostart for `nm-tray`.** The package already ships
  `/etc/xdg/autostart/nm-tray-autostart.desktop`; a second entry starts a second instance
  and you get **two tray icons**.
