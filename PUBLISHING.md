# Publishing SmokeMainline

Run `./publish.sh` on the Mac and select a component, or start with
`./publish.sh kernel`. Review the draft, its source commit and its
checksums. Answering no leaves the draft available for a later release.

## Release notes

Write a short list of user-visible changes in English. GitHub release pages
use only the English list. Keep the matching Russian translation with the
app in `rootfs/apps/mipad-manager/history/<tag>.json`. The two arrays in
[the example](rootfs/apps/mipad-manager/history/manager-2026.12.16.2.json)
travel together in the signed update manifest for the manager. Keep them
under 5,000 UTF-8 bytes combined. For a release without a checked-in file,
supply `--notes FILE` or enter the two lists at the interactive prompt.

Review the notes in the draft. Changing the draft body after signing stops
publication. An interrupted upload keeps its original notes.

## Non-interactive use

For an independent kernel update on public k0 installations, set
`K0_KEY` to the path of the matching APP signing key on the release host
before preparing the draft. Verify that the draft includes
`k0-working.bin` alongside `kernel.zip`. Without that key the publisher
creates a standalone kernel release and working-only k0 installations
cannot use it. See [kernel updates](Documentation/k0.md#kernel-updates-in-mipad-manager).

An agent can prepare a draft and report the JSON result for review.

```sh
./publish.sh prepare kernel
```

The result includes `id`, `github_id`, `repo`, `commit`, `sources`, `tag`,
`versions`, `files` and `url`. Use the exact returned `id` to publish an
approved release. For example, a draft with ID `kernel-2026.12.16` uses

```sh
./publish.sh publish kernel-2026.12.16
```

A request to prepare a draft stops after the first command. An explicit
request to publish a specific build authorizes both steps. Neither
command reads the terminal. The result goes to stdout and diagnostics
go to stderr. A nonzero exit means the operation needs attention.

| Component | GitHub repository | Example tag | Download |
| --- | --- | --- | --- |
| `debian` | SmokeMainline | `debian-2026.12.16` | `SmokeMainline-mocha.zip`, installation guide and checksums |
| `kernel` | SmokeMainline | `kernel-2026.12.16` | `kernel.zip` with public boot image and matching module package |
| `system` | SmokeMainline | `system-2026.12.16` | Inventory and individual armhf device packages |
| `k0` | SmokeMainline | `k0-2026.12.21.1` | `loader.k0`, `k0.json` and optional first-install files |
| `manager` | SmokeMainline | `manager-2026.12.16` | `mipad-manager.deb` |
| `mesa` | SmokeMesa | `2026.12.16` | `mesa.zip` with the five armhf packages |

Versions follow the UTC day. A second manager release on the same day
gets `manager-2026.12.16.1` and Debian package version `2026.12.16.1`.
Each component counts separately. Kernel and Mesa retain their native
package versions in signed manifests. GitHub titles show the upstream
versions. MiPad Manager combines the upstream version and the full
calendar revision, for example `7.3.9-2026.12.16.1` or `26.3.2-2026.12.16`.
It shows only the upstream version for a build without a matching release.
Only the full installer requests GitHub's Latest badge
in SmokeMainline. OrangeFox is installed separately.

## k0 releases

Use a verified Mocha integration ZIP with the public APP key and a calendar
version. The publisher uses that version verbatim, including its revision.
The archive must declare a K0BR v2 boot report. Publish a compatible Manager
first, see [boot report size](Documentation/k0.md#boot-report-size).
It does not build k0 or Linux. The Mac needs C++17, pkg-config, OpenSSL and
libfdt. Check the archive digest independently before signing.

```sh
export RELEASE_KEY="$HOME/.config/smokemainline/release-ed25519.pem"
mkdir "$K0_DIR"
python3 scripts/k0_loader.py "$K0_PACKAGE" "$K0_PUBLIC_RAW" "$K0_DIR/loader.k0" \
    --checksum "$K0_SHA256" --signer "$RELEASE_KEY"
```

One signed template updates every compatible public installation. To offer
first installation and restore as well, run the following for each supported standalone
kernel release, using a distinct output name in the same directory.

```sh
python3 scripts/k0_install.py "$RELEASE" "$K0_PACKAGE" "$K0_SHA256" \
    "$K0_DIR/$(basename "$RELEASE").k0" --app-key "$K0_KEY" --signer "$RELEASE_KEY"
```

`K0_PUBLIC_RAW` is the 32-byte public APP key. Only the first installation
needs `K0_KEY`, the matching private APP key. Keep keys outside the input
directory. All files must share the same template, size word, key and version.
The publisher verifies the signed records, names installation files by
standalone image digest and includes their sizes and hashes in `k0.json`.

```sh
./publish.sh prepare k0 --k0-dir "$K0_DIR" --notes "$NOTES"
# Review the draft, then use the exact ID returned by prepare.
./publish.sh publish k0-2026.12.21.1
```

The signed manifest binds the index to the versioned release. Publication
verifies the downloads before switching `k0-channel/latest.json`. Include
all supported first-install files in each release. The Manager only checks
the latest index. A restore uses the latest kernel release, so publish k0
with an installer for that release after every new kernel. See
[installation and restore](Documentation/k0.md#installing-and-restoring-k0).

## System packages

Run `./publish.sh prepare system`. This builds only the device packages.
The first row of [the inventory](rootfs/system/packages) sets the release
version. Match it to the next UTC calendar tag. Each following row names
one package and its own calendar version.

- To add a package, use the prefix `smokemainline-system-` and create a
  recipe in `rootfs/system/` named after its suffix. The recipe receives a
  package root directory and prints a one-line English description.
- To update a package, change its recipe or inputs and bump its version.
  Unchanged package versions must keep identical bytes.
- To retire a package, replace its version with `remove`. Keep the entry in
  future inventories so tablets can skip releases. The manager only removes
  an unchanged package recorded in the previous installed inventory.
  It leaves dpkg configuration files intact.

Every release contains all active packages, so devices can skip releases.
The manager downloads the small inventory and only missing or changed
packages. A reboot applies them without a network connection. The inventory
package is installed last. Keep dependencies within the base Debian image.
Never include a root filesystem, a kernel, Mesa or the manager in this group.

## Prerequisites

- On the Mac use Python 3.11+, OpenSSL 3+, Git and SSH. Keep clean
  `SmokeMainline` and `SmokeMesa` checkouts side by side on `patches`.
  Push the intended commits to their original repositories first.
- Use the existing Git HTTPS login on the Mac for the two GitHub
  repositories. The publisher asks Git's credential helper for the exact
  origin without a login prompt. It uses the GitHub REST API directly.
  To override the Git login, supply `SMOKE_GITHUB_TOKEN` or `GITHUB_TOKEN`
  through the process environment. The account needs [release access](https://docs.github.com/en/rest/releases/releases#create-a-release)
  with `Contents: write`. Keep credentials out of commands and build files.
- Keep the private Ed25519 signing key at
  `~/.config/smokemainline/release-ed25519.pem` with mode 0600.
  It must match [the public key](rootfs/apps/mipad-manager/data/release.pub)
  installed on the tablet. Only the Mac signs component manifests.
- The SSH host defaults to `kernel-build` and can be set with
  `SMOKE_BUILD_HOST`. The two Linux checkouts live under
  `~/DATA/projects/`. Both must allow a clean fast-forward to the exact
  commits on the Mac. Use the [public build prerequisites](DEBIAN.md#build-a-public-gnome-candidate).
  In SmokeMainline put the custom `mkbootimg` and ARM `busybox` under
  `.smoke/boot-tools/`. The Mesa build uses the sibling checkout's
  `.smoke/armhf-deb` sysroot and checks SmokeMainline's
  `.smoke/mesa/{env,hosttools/usr}/bin` for Meson, Ninja and the matching
  Wayland scanner. Docker builds the armhf packages and the public rootfs.

## First release and updates

Each component has one mutable GitHub prerelease for its signed
`latest.json`. SmokeMainline hosts `kernel-channel`, `system-channel`, `k0-channel` and `manager-channel`.
SmokeMesa hosts `mesa-channel`. The publisher checks the repository
setting before creating a missing channel. That one-time check requires
[administrative read access](https://docs.github.com/en/rest/repos/repos#check-if-immutable-releases-are-enabled-for-a-repository).
An admin can also create the channel prereleases ahead of time. Create
them before [enabling immutable releases](https://docs.github.com/en/code-security/how-tos/secure-your-supply-chain/establish-provenance-and-integrity/prevent-release-changes).
Versioned releases can then be immutable.

Use a manager that understands calendar tags in the first public image.
The older development manager 0.2.1 only accepts numbered download paths.
A Debian build reuses the published manager when available. Before the
first manager publication it builds the app from the checkout using the
date of its last source change. The full installer never advances a
component channel. A newer component can ship without a rootfs rebuild.

Keep kernel and Mesa independently installable. Only use
`prepare kernel --peer VERSION` or `prepare mesa --peer VERSION` if an
exact dependency is necessary. Use the Debian package version currently
published on the other channel. Release a compatible intermediate version
first if both sides need changes.

## Resuming a release

Keep the Mac's ignored `.smoke/publish/<id>/` directory until the release
is complete. Repeat `prepare` for an interrupted upload. Repeat
`publish <id>` if publishing or promoting the release was interrupted.
Both commands check the saved plan against GitHub. Resolve an unexpected
change to a draft before continuing.

The publisher checks the public download against the Mac's SHA-256
before promoting its manifest. It stages the new manifest, keeps the
previous file during the rename and checks the public channel before
cleaning up. If GitHub still serves an older cached file, retry the same
ID later. A retry never intentionally moves the channel backwards.

Local tests use disposable keys and an in-memory GitHub substitute.

```sh
python3 -m unittest discover -s tests -p test_publish.py
```
