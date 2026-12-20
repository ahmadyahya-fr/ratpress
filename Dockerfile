# syntax=docker/dockerfile:1
# ratpress v1.5.1 — minimal FROM scratch runtime image (~4 MB).
# The binary is the pure-Rattle static-PIE Linux x86_64 release asset,
# downloaded and SHA-256 verified at build time (no binaries in git).

FROM --platform=linux/amd64 alpine:3.21 AS fetch
ARG RATPRESS_VERSION=1.5.1
ARG RATPRESS_SHA256=63ff8bb4aa79513bd7aac1991d40a3fc80c627f2bf8dcda0b94e90a3150605aa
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
