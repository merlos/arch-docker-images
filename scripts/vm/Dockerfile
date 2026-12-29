# Private CI runner only, never published. Both roots come from verified inputs.
FROM scratch AS guest
ADD guest-rootfs.tar.gz /

FROM scratch AS kernel
ADD linux-armv7.tar.gz /

FROM scratch AS busybox
ADD mkinitcpio-busybox.tar.gz /

FROM scratch AS runner
ADD rootfs.tar.gz /
COPY upstream.asc provenance.json target.env /usr/share/arch-docker-images/
COPY entrypoint.sh /usr/local/bin/arch-image-entrypoint
COPY setup.sh /usr/local/bin/arch-image-setup
RUN --mount=type=bind,source=bootstrap-packages,target=/bootstrap-packages \
    /bin/bash /usr/local/bin/arch-image-setup base && \
    /usr/local/bin/arch-image-entrypoint pacman --disable-sandbox-filesystem \
      -Syu --noconfirm --needed qemu-system-arm e2fsprogs cpio docker python && \
    gpgconf --homedir /etc/pacman.d/gnupg --kill all && \
    rm -rf /etc/pacman.d/gnupg
COPY --from=guest / /vm-root/
COPY --from=kernel /boot/ /vm-kernel/
COPY --from=kernel /usr/lib/modules/ /vm-root/usr/lib/modules/
COPY --from=busybox /usr/lib/initcpio/busybox /vm-busybox
COPY guest.asc /vm-root/usr/share/arch-docker-images/upstream.asc
COPY guest.env /vm-root/usr/share/arch-docker-images/target.env
COPY entrypoint.sh /vm-root/usr/local/bin/arch-image-entrypoint
COPY vm-init.sh /vm-root/usr/local/bin/arch-image-vm-init
COPY initramfs.sh launch.py /vm-tools/
COPY emulation.json /vm-tools/emulation.json
COPY guest-rootfs.json /vm-tools/guest-rootfs.json
COPY project/ /project/
ENTRYPOINT ["/usr/bin/python3", "/vm-tools/launch.py"]
