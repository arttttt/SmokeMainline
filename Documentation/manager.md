# MiPad Manager source guide

Read this page before changing `rootfs/apps/mipad-manager`. It describes
where code belongs and which rules a change has to follow. The behavior of
the loader itself is described in [k0.md](k0.md).

## Layout

| Folder | Responsibility | May include |
|---|---|---|
| `core/` | State that every program reads: components, installed versions, battery, translated text, shared paths | nothing else |
| `k0/` | k0 formats and transactions on LNX, APP and UDA | `core/` |
| `helper/` | `mipad-update`: checks and downloads as the user, installs as root | `core/`, `k0/` |
| `ui/` | The `mipad-manager` window | `core/`, and `k0/` only to read a package before the user confirms it |
| `indicator/` | The status icon in the GNOME session | `core/` |
| `data/` | Units, the polkit policy, icons and the release key, installed as they are | |
| `po/`, `history/` | Texts and release notes | |
| `tools/` | Programs that run only while building the package | |

`build` compiles every `.cpp` file in `ui/`, `indicator/` and `helper/` into
the program of that folder. A new file needs no registration.

## Single responsibility

- One file has one reason to change. `helper/download.cpp` knows HTTP and
  nothing about packages. `helper/release.cpp` knows the signed manifest and
  nothing about the network.
- One function does one step. If a function needs comments to separate its
  parts, make the parts functions. Look at anything longer than about 50
  lines twice. A transaction may be longer when its order is the point, as in
  `k0::install_loader`: the reader has to see that LNX is written last.
- The window shows state and starts commands. It never decides whether an
  installation is safe. The helper checks everything again as root, because
  any program can call it.

## Open for extension

- Everything that differs between components by value is a column of the table
  in `core/components.hpp`. A new component is a new row, plus the code for
  behavior that only it has.
- Every command of the helper is a row in `helper/main.cpp` with its
  arguments, its caller and its lock. Never check the user ID or take the lock
  inside a command.
- Compare a component ID only for behavior that no other component has. If
  two components need the same exception, add a column.

## Substitution and narrow interfaces

- `k0::Device` and `k0::Copy` provide the same storage. Transactions take
  either as a template argument, so tests run the shipped code on ordinary
  files. Do not add a branch for tests to the shipped code.
- Pass a function the values it needs. `k0/` receives a callback to unpack a
  package and does not know the helper. `ui/loader.cpp` receives a small
  `LoaderView` and does not know the cards of the updates page.
- Headers contain only what other files use. Everything else in a `.cpp` file
  is `static`.

## Do not repeat yourself

- One fact has one place. Shared paths are in `core/paths.hpp`, exit codes in
  `core/issue.hpp`, component properties in the table.
- Use the existing helpers: `app::run` for a program that blocks the window,
  `app::ask` for a confirmation, `app::show_issue` for an error,
  `require` and `k0::check` for a condition.
- Repair, reinstallation and the first installation are one path. Before
  adding a second way to do something, make the first one accept the new
  starting state.
- Two similar lines are not duplication if they change for different reasons.

## Keep it simple

- Write the code that the current feature needs. No settings, layers or
  formats for later.
- Prefer a table and a loop to a chain of conditions, and an early return to
  nesting.
- Remove what a change makes unnecessary in the same change: old states, old
  formats, messages and tests. Keep support for an older format only while
  released versions still write it, and say so in a comment.
- A broken state needs one action that always works, such as Restore for k0.
  Do not give every cause its own state, message and button.
- Comments explain why. Names explain what.

## Safety

These rules win over all others:

- Only the unprivileged process uses the network. The root helper takes data
  from standard input, checks the signature and never takes a path from the
  user.
- Prepare and verify everything before the first destructive write. Write LNX
  last. Losing power after any write must leave a system that starts or that
  recovery can start.
- Report a failure with a `UpdateIssue`. Its number is the exit code and
  crosses pkexec, so never reuse or renumber one.

### Installation before login

Mesa, System and a kernel without k0 are installed by `helper/offline.cpp`
after a restart. Every step can be repeated:

- The files stay in `/var/lib/mipad-manager/pending` and the `/system-update`
  link stays in place until the end. After a power cut the next boot repeats
  the installation once. If that is cut short too, or the battery is too low
  to write LNX, the tablet starts normally and the window offers **Finish**.
- After an error the files are deleted and the release is offered again. A
  package that dpkg could not finish counts as not installed.
- A kernel adds its modules first, then writes LNX and reads it back, and
  updates the package last. The kernel in LNX has its modules at each point.
  The modules of the old kernel stay until the next kernel update.
- The installed kernel is the running one. The package can differ from LNX.

Without k0, power loss during the write of LNX still needs a computer.

## Text

Use an ID such as `_("action.check")` and add it to both `po/en.po` and
`po/ru.po`. In a table, mark it with `N_()` and translate it where it is
shown. The build fails on a missing translation and on visible text in the
code. A new function that shows text has to be listed in `VISIBLE` in
`tools/check-messages.py`.

## Checking a change

1. Run the unit tests: `cd tests && python3 -m unittest`. They compile the
   headers of `core/` and `k0/` and work on ordinary files.
2. Build the package as described in [DEBIAN.md](../DEBIAN.md). It must
   compile without warnings.
3. After changing `helper/offline.cpp` or `helper/packages.cpp`, run
   [the offline update test](../tests/offline_install/run.sh) on a tablet.
4. After changing `k0/` or `helper/loader.cpp`, run
   [the installer test](../tests/k0_install/run.sh) on a tablet. It works on
   image files, covers damaged systems and stops the installation after
   different writes. It does not touch the real partitions.
5. After changing `ui/`, open every page and dialog that the change affects,
   in Russian too, since its texts are longer.

Keep moving code and changing behavior in separate commits.
