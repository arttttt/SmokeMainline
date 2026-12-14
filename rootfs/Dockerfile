# SPDX-License-Identifier: GPL-2.0-only
# Build the filesystem in Docker. The host only receives the packed image.
FROM --platform=$BUILDPLATFORM debian:bookworm-slim AS tools
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        qemu-user-static squashfs-tools && rm -rf /var/lib/apt/lists/*

FROM debian:trixie-slim AS system
# The server uses binfmt_misc without the F flag. Keep the interpreter
# available inside the target container for maintainer scripts too.
RUN --mount=type=bind,from=tools,source=/usr/bin/qemu-arm-static,target=/usr/bin/qemu-arm-static \
    set -eu; test "$(dpkg --print-architecture)" = armhf; \
    export DEBIAN_FRONTEND=noninteractive; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        ca-certificates dbus iproute2 kmod openssh-server procps seatd udev \
        weston wayland-utils libinput-tools libdrm-tests fonts-dejavu-core; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/* /var/log/*; \
    rm -f /etc/ssh/ssh_host_* /var/lib/dbus/machine-id /usr/sbin/policy-rc.d; \
    : > /etc/machine-id; \
    ln -s /etc/machine-id /var/lib/dbus/machine-id; \
    test -x /usr/bin/weston; test -x /usr/sbin/sshd; \
    dpkg-query -W -f='${binary:Package}\t${Version}\n' > /usr/share/smoke-packages.tsv; \
    weston --version

FROM tools AS pack
COPY --from=system / /target/
RUN set -eu; mkdir -p /out; \
    test ! -s /target/usr/bin/qemu-arm-static; \
    test ! -e /target/etc/ssh/ssh_host_ed25519_key; \
    mksquashfs /target /out/debian-armhf.squashfs -noappend -no-progress \
        -processors 4 -comp xz -b 256K; \
    unsquashfs -s /out/debian-armhf.squashfs; \
    cp /target/usr/share/smoke-packages.tsv /out/packages.tsv; \
    cd /out; sha256sum debian-armhf.squashfs > SHA256SUMS

FROM scratch AS artifact
COPY --from=pack /out/ /
