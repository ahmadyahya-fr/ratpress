# syntax=docker/dockerfile:1
# ratpress v1.5.1 — minimal FROM scratch runtime image (~4 MB), running as non-root (65534).
# The binary is the pure-Rattle static-PIE Linux x86_64 release asset,
# downloaded and SHA-256 verified at build time (no binaries in git).
# RATPRESS_VERSION and RATPRESS_SHA256 are bumped together once the v1.5.2 release zip is
# published; until then the image ships the v1.5.1 binary.

FROM --platform=linux/amd64 alpine:3.21 AS fetch
ARG RATPRESS_VERSION=1.5.1
ARG RATPRESS_SHA256=63ff8bb4aa79513bd7aac1991d40a3fc80c627f2bf8dcda0b94e90a3150605aa
WORKDIR /dist
RUN wget -q -O ratpress.zip "https://github.com/ahmadyahya-fr/ratpress/releases/download/v${RATPRESS_VERSION}/ratpress-v${RATPRESS_VERSION}-linux-x86_64.zip" \
 && echo "${RATPRESS_SHA256}  ratpress.zip" | sha256sum -c - \
 && unzip -q ratpress.zip ratpress 'fonts/*' \
 && rm ratpress.zip \
 && chmod 0755 ratpress \
 && chmod -R a+rX fonts
# FROM scratch has no shell, so the writable directories are prepared here.
RUN mkdir -p /work /out && chown 65534:65534 /work /out

FROM scratch
# The binary and fonts stay root-owned: the runtime user can read but not modify them.
COPY --from=fetch /dist/ratpress /ratpress
COPY --from=fetch /dist/fonts /fonts
COPY --from=fetch --chown=65534:65534 /work /work
COPY --from=fetch --chown=65534:65534 /out /out
USER 65534:65534
WORKDIR /work
ENTRYPOINT ["/ratpress"]
