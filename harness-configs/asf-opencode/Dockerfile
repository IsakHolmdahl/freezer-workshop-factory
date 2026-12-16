# Set by scripts/build-harness.py / scripts/ci-images.py (a scion-base image).
ARG BASE_IMAGE
FROM ${BASE_IMAGE}

ARG OPENCODE_VERSION=1.19.5
ARG AST_GREP_VERSION=0.51.1
ARG KATA_VERSION=0.24.0
ARG KATA_SHA256_AMD64=caf88153d8809803b32f3f027e455d99e15f0d0277c1b6cb9aa933d2e762f423
ARG KATA_SHA256_ARM64=4e8de1771d2d74cceec8fbb167bab95f416eb4fcc8414bc1b72c129b41444a34
ARG RTK_VERSION=1.0.0
ARG RTK_SHA256_AMD64=9a0f4f8240a0701d9c409dcd9afc1f6f1e8625d55299d84af17fcd26d0b70600
ARG RTK_SHA256_ARM64=318d1b3b8438a260762f2a5b050bd5a61ebaa7bec13f37c475ca1d6372a3b61d

USER root
# ripgrep and fd are OpenCode's file search tools (Debian names the fd binary fdfind).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates python3 python3-requests fd-find ripgrep \
    && ln -sf /usr/bin/fdfind /usr/local/bin/fd \
    && rm -rf /var/lib/apt/lists/*

# Docker Desktop shows the bind-mounted /workspace as owned by root, so git
# (as the agent user) distrusts a repo there and sciontool's clone fails with
# "--stdin requires a git repository". System config, since HOME is a mount.
RUN git config --system --add safe.directory /workspace

RUN mkdir -p /home/scion/.config/opencode /home/scion/.local/share/opencode /home/scion/.cache && \
  chown -R scion:scion /home/scion/.config /home/scion/.local /home/scion/.cache

# Install pinned Kata and rtk binaries (SHA-256 verified per architecture).
RUN set -eu; cd /tmp \
    && case "$(uname -m)" in \
         x86_64) \
           ARCH="amd64"; \
           KATA_SHA256="${KATA_SHA256_AMD64}"; \
           RTK_TRIPLE="x86_64-unknown-linux-musl"; \
           RTK_SHA256="${RTK_SHA256_AMD64}" ;; \
         aarch64|arm64) \
           ARCH="arm64"; \
           KATA_SHA256="${KATA_SHA256_ARM64}"; \
           RTK_TRIPLE="aarch64-unknown-linux-gnu"; \
           RTK_SHA256="${RTK_SHA256_ARM64}" ;; \
         *) echo "unsupported arch: $(uname -m)" >&2; exit 1 ;; \
       esac \
    && curl -fsSLo kata.tgz "https://github.com/kenn-io/kata/releases/download/v${KATA_VERSION}/kata_${KATA_VERSION}_linux_${ARCH}.tar.gz" \
    && echo "${KATA_SHA256}  kata.tgz" | sha256sum -c - \
    && tar xzf kata.tgz kata && install -m 755 kata /usr/local/bin/kata-real && rm -f kata.tgz kata \
    && curl -fsSLo rtk.tgz "https://github.com/rtk-ai/rtk/releases/download/v${RTK_VERSION}/rtk-oss-${RTK_TRIPLE}.tar.gz" \
    && echo "${RTK_SHA256}  rtk.tgz" | sha256sum -c - \
    && tar xzf rtk.tgz rtk && install -m 755 rtk /usr/local/bin/rtk && rm -f rtk.tgz rtk \
    && kata-real version && rtk --version | grep -qx "rtk ${RTK_VERSION}"

COPY --chmod=755 image/kata.sh /usr/local/bin/kata

# Agent-facing tool notes; tool layers add /etc/scion-tools/<tool>.md.
COPY image/TOOLS.md /etc/scion-tools/00-base.md

# OpenCode (pinned) and ast-grep, on the base image's Node.
RUN npm install -g opencode-ai@${OPENCODE_VERSION} @ast-grep/cli@${AST_GREP_VERSION} \
    && opencode --version && ast-grep --version \
    && npm cache clean --force

# OpenCode's plugin dependency, installed once here. Because the agent home has
# plugins/, OpenCode otherwise installs @opencode-ai/plugin into
# ~/.config/opencode on every new agent's first start, in-process and CPU-bound
# (about a minute). provision.py links this node_modules into the agent home.
# Owned by scion so a reinstall OpenCode might attempt still works (container
# layers are per container, so it cannot affect other agents).
RUN mkdir -p /opt/opencode-deps && cd /opt/opencode-deps \
    && npm install --no-audit --no-fund --save-exact "@opencode-ai/plugin@${OPENCODE_VERSION}" \
    && test -f package.json && test -f package-lock.json \
    && test -d node_modules/@opencode-ai/plugin \
    && chown -R scion:scion /opt/opencode-deps \
    && npm cache clean --force

# sciontool init (provisioning, hooks) -> asf-entrypoint (Kata/trace env) -> opencode.
COPY --chmod=755 asf-entrypoint.py /usr/local/bin/asf-entrypoint
ENTRYPOINT ["sciontool", "init", "--", "/usr/local/bin/asf-entrypoint"]
WORKDIR /workspace
