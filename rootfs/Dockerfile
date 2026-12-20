# SPDX-License-Identifier: GPL-2.0-only
# Build the filesystem in Docker. The host only receives the packed image.
FROM --platform=$BUILDPLATFORM debian:bookworm-slim AS tools
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        qemu-user-static squashfs-tools && rm -rf /var/lib/apt/lists/*

FROM debian:trixie-slim AS system
# The server uses binfmt_misc without the F flag. Keep the interpreter
# available inside the target container for maintainer scripts too.
RUN --mount=type=bind,from=tools,source=/usr/bin/qemu-arm-static,target=/usr/bin/qemu-arm-static \
    --mount=type=bind,from=smokemesa,target=/smokemesa \
    set -eu; test "$(dpkg --print-architecture)" = armhf; \
    (cd /smokemesa && sha256sum --check SHA256SUMS); \
    set -- /smokemesa/*.deb; test "$#" -eq 5; \
    for package do \
        test "$(dpkg-deb -f "$package" Source)" = smokemesa; \
        test "$(dpkg-deb -f "$package" Architecture)" = armhf; \
    done; \
    export DEBIAN_FRONTEND=noninteractive; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        ca-certificates dbus e2fsprogs iproute2 kmod openssh-server procps seatd udev \
        weston wayland-utils libinput-tools libdrm-tests fonts-dejavu-core \
        libegl1 libgles2 libgl1 "$@"; \
    for pkg in libegl-mesa0 libgbm1 libgl1-mesa-dri libglx-mesa0 mesa-libgallium; do \
        test "$(dpkg-query -W -f='${source:Package}' "$pkg")" = smokemesa; \
    done; \
    cmp /smokemesa/revision /usr/share/smokemesa/revision; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/* /var/log/*; \
    rm -f /etc/ssh/ssh_host_* /var/lib/dbus/machine-id /usr/sbin/policy-rc.d; \
    : > /etc/machine-id; \
    ln -s /etc/machine-id /var/lib/dbus/machine-id; \
    test -x /usr/bin/weston; test -x /usr/sbin/sshd; \
    dpkg-query -W -f='${binary:Package}\t${Version}\n' > /usr/share/smoke-packages.tsv; \
    weston --version

# Resolve an offline test session against the same Debian system as the image.
FROM system AS desktop-packages
RUN --mount=type=bind,from=tools,source=/usr/bin/qemu-arm-static,target=/usr/bin/qemu-arm-static \
    set -eu; export DEBIAN_FRONTEND=noninteractive; \
    mkdir -p /offline/partial; \
    apt-get update; \
    apt-get -o Dir::Cache::archives=/offline --download-only install -y --no-install-recommends \
        gnome-shell gnome-session-bin gnome-session-common gnome-settings-daemon gsettings-desktop-schemas \
        dbus-x11 xwayland xterm xdotool mesa-utils libgl1-mesa-dri \
        python3-gi gir1.2-gtk-3.0 gir1.2-atspi-2.0 at-spi2-core \
        mutter x11-utils x11-xserver-utils adwaita-icon-theme fonts-cantarell; \
    cd /offline; rm -rf partial lock; \
    for deb in ./*.deb; do \
        case "$(dpkg-deb -f "$deb" Source)" in mesa|mesa\ *) exit 1 ;; esac; \
    done; \
    sha256sum ./*.deb > SHA256SUMS

FROM scratch AS gnome
COPY --from=desktop-packages /offline/ /

FROM tools AS pack
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        e2fsprogs android-sdk-libsparse-utils && rm -rf /var/lib/apt/lists/*
COPY --from=system / /target/
COPY files/ /target/
ARG ROOTFS_MIB=2048
RUN set -eu; mkdir -p /out /target/etc/systemd/system/multi-user.target.wants; \
    test ! -s /target/usr/bin/qemu-arm-static; \
    test ! -e /target/etc/ssh/ssh_host_ed25519_key; \
    test -s /target/usr/lib/systemd/systemd; \
    test -L /target/usr/sbin/init; \
    test -s /target/etc/xdg/weston/weston.ini; \
    test -s /target/usr/lib/systemd/system/ssh.service; \
    test -s /target/usr/lib/systemd/system/seatd.service; \
    chmod 0755 /target/usr/local/sbin/smoke-*; \
    cd /target/etc/systemd/system; \
    ln -sfn ../smoke-usb.service multi-user.target.wants/smoke-usb.service; \
    ln -sfn /usr/lib/systemd/system/ssh.service multi-user.target.wants/ssh.service; \
    ln -sfn /usr/lib/systemd/system/multi-user.target default.target; \
    ln -sfn /dev/null ssh.socket; \
    rm -f /target/etc/resolv.conf /target/.dockerenv; \
    touch /target/etc/resolv.conf; \
    cd /out; cp /target/usr/share/smoke-packages.tsv packages.tsv; \
    test "$ROOTFS_MIB" -ge 1024 && test "$ROOTFS_MIB" -le 16384; \
    truncate -s "${ROOTFS_MIB}M" /disk.raw; \
    mkfs.ext4 -q -F -b 4096 -m 1 -L SmokeDebian -d /target /disk.raw; \
    img2simg /disk.raw debian-armhf.img 4096; rm /disk.raw; \
    simg2img debian-armhf.img /check.raw; e2fsck -fn /check.raw; \
    debugfs -R 'cat /etc/smokemainline-release' /check.raw | grep -qx smokemainline-armhf-v1; \
    debugfs -R 'cat /etc/xdg/weston/weston.ini' /check.raw | cmp - /target/etc/xdg/weston/weston.ini; \
    rm /check.raw; \
    sha256sum debian-armhf.img > SHA256SUMS

FROM scratch AS artifact
COPY --from=pack /out/ /
