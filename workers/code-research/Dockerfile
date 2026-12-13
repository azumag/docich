FROM debian:trixie-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ripgrep ca-certificates coreutils \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid 10001 research \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin research \
    && mkdir -p /workspace \
    && chown 10001:10001 /workspace

USER 10001
WORKDIR /workspace
CMD ["sleep", "infinity"]
