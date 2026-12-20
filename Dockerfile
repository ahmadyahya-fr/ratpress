# syntax=docker/dockerfile:1
# ratpress v1.5.1 — minimal FROM scratch runtime image (~3.7 MB).
# The binary is the pure-Rattle static-PIE Linux x86_64 release asset,
# downloaded and SHA-256 verified at build time (no binaries in git).

FROM --platform=linux/amd64 alpine:3.21 AS fetch
ARG RATPRESS_VERSION=1.5.1
# TODO(release): RATPRESS_SHA256 below is still the v1.5.0 asset digest. v1.5.1 is not
# tagged/published yet, so its release zip does not exist. Once v1.5.1 is published, replace it
# with the SHA-256 of ratpress-v1.5.1-linux-x86_64.zip (sha256sum of the release asset).
# Until then the build fails at the download / checksum step rather than shipping an
# unverified binary; override with --build-arg RATPRESS_VERSION=... RATPRESS_SHA256=... if needed.
ARG RATPRESS_SHA256=50453ae6ad1961f430c3a033dbaca19f05ac4f736fe42cbf9547c65d54b228fd
WORKDIR /out
RUN wget -q -O ratpress.zip "https://github.com/ahmadyahya-fr/ratpress/releases/download/v${RATPRESS_VERSION}/ratpress-v${RATPRESS_VERSION}-linux-x86_64.zip" \
 && echo "${RATPRESS_SHA256}  ratpress.zip" | sha256sum -c - \
 && unzip -q ratpress.zip ratpress 'fonts/*' \
 && rm ratpress.zip \
 && chmod 0755 ratpress

FROM scratch
COPY --from=fetch /out/ratpress /ratpress
COPY --from=fetch /out/fonts /fonts
WORKDIR /work
ENTRYPOINT ["/ratpress"]
