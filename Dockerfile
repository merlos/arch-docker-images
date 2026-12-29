# The only base is the signature-verified upstream root filesystem.
FROM scratch AS base
ADD rootfs.tar.gz /
COPY upstream.asc provenance.json /usr/share/arch-docker-images/
COPY entrypoint.sh /usr/local/bin/arch-image-entrypoint
COPY setup.sh /usr/local/bin/arch-image-setup
COPY target.env /usr/share/arch-docker-images/target.env
RUN --mount=type=bind,source=bootstrap-packages,target=/bootstrap-packages \
    /bin/bash /usr/local/bin/arch-image-setup base
ENV LANG=C.UTF-8
LABEL org.opencontainers.image.title="Arch-family Linux" \
      org.opencontainers.image.description="Project-maintained image from a verified upstream rootfs" \
      org.opencontainers.image.source="https://github.com/merlos/arch-docker-images"
ENTRYPOINT ["/usr/local/bin/arch-image-entrypoint"]
CMD ["/bin/bash"]

FROM base AS base-devel
RUN ["/bin/bash", "/usr/local/bin/arch-image-setup", "base-devel"]
