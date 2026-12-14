# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Redis 8.10.3 with Intel SVS optimisations for the SVS-VAMANA vector index.
#
# The official redis:8.10.3 image has SVS-VAMANA, but asks for COMPRESSION LVQ* / LeanVec* quietly
# become 8-bit scalar compression (GlobalSQ8). This image rebuilds only the search module
# (redisearch.so) with BUILD_INTEL_SVS_OPT=yes, so LVQ and LeanVec are real. Everything else
# (redis-server, the other modules, entrypoint) is the official redis:8.10.3 image.
#
# LVQ / LeanVec run on Intel Xeon processors with AVX-512. See NOTICE for licensing: the build
# downloads Intel's prebuilt SVS library, and Redis with that library is used under RSALv2.
#
# Build and push to your own registry, then set redis_stack_svs_image / redis_stack_svs_tag:
#   docker build -t <registry>/redis-intel-svs:8.10.3 .
#   docker push <registry>/redis-intel-svs:8.10.3
ARG REDIS_VERSION=8.10.3
# SHA256 of redis-full.tar.gz for REDIS_VERSION (from the Redis GitHub release); change both together.
ARG REDIS_FULL_SHA256=5e0c00ed77f789fb1a4a30f1fbb58a793cc88c41c0f11f0e38e1b4f192991188

# Build on the same image the module runs in, so the C library and other system libraries match.
FROM redis:${REDIS_VERSION} AS builder
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
ARG REDIS_VERSION
ARG REDIS_FULL_SHA256
ARG http_proxy
ARG https_proxy
ENV DEBIAN_FRONTEND=noninteractive
# `make bootstrap` installs packages with sudo, and sudo drops proxy variables: give apt the proxy
# directly and let sudo keep the variables (no effect when no proxy is set).
RUN if [ -n "${http_proxy:-}" ]; then echo "Acquire::http::Proxy \"${http_proxy}\";" > /etc/apt/apt.conf.d/99proxy; fi \
    && if [ -n "${https_proxy:-}" ]; then echo "Acquire::https::Proxy \"${https_proxy}\";" >> /etc/apt/apt.conf.d/99proxy; fi
# hadolint ignore=DL3008
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates wget make sudo git \
    && rm -rf /var/lib/apt/lists/* \
    && echo 'Defaults env_keep += "http_proxy https_proxy no_proxy HTTP_PROXY HTTPS_PROXY NO_PROXY"' > /etc/sudoers.d/keep-proxy \
    && chmod 0440 /etc/sudoers.d/keep-proxy
# The release tarball bundles the module sources at the versions of this Redis release.
WORKDIR /usr/src/redis
RUN wget -q -O /tmp/redis-full.tar.gz "https://github.com/redis/redis/releases/download/${REDIS_VERSION}/redis-full.tar.gz" \
    && echo "${REDIS_FULL_SHA256}  /tmp/redis-full.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/redis-full.tar.gz --strip-components=1 -C /usr/src/redis && rm /tmp/redis-full.tar.gz
# The toolchain the modules need (LLVM, CMake, Rust), in this build stage only.
RUN make bootstrap
# BUILD_INTEL_SVS_OPT=yes: RediSearch links Intel's prebuilt SVS library (LVQ / LeanVec).
# `make build redisearch`: Redis core plus only the search module (the other modules are not used).
RUN export BUILD_TLS=yes BUILD_INTEL_SVS_OPT=yes DISABLE_WERRORS=yes && make -j "$(nproc)" build redisearch
# redisearch.so, the shared libraries it needs that the runtime image lacks, and the licence texts.
RUN so="$(find /usr/src/redis/modules -name redisearch.so -type f | head -1)" && echo "module: ${so}" \
    && mkdir -p /out/lib /out/licenses && cp "${so}" /out/redisearch.so \
    && ldd /out/redisearch.so | awk '/=> \// {print $3}' | { grep -iE 'svs|mkl|tbb|omp' || true; } | xargs -r -I{} cp -L {} /out/lib/ \
    && cp /usr/src/redis/LICENSE.txt /out/licenses/redis-LICENSE.txt \
    && find /usr/src/redis/modules -ipath '*svs*' -iname 'LICENSE*' -type f -print \
       | while read -r f; do cp "$f" "/out/licenses/$(basename "$(dirname "$f")")-$(basename "$f")"; done \
    && ldd /out/redisearch.so && ls -la /out/lib /out/licenses

FROM redis:${REDIS_VERSION}
COPY --from=builder /out/redisearch.so /usr/local/lib/redis/modules/redisearch.so
COPY --from=builder /out/lib/ /usr/local/lib/redis/intel-svs/
COPY --from=builder /out/licenses/ /usr/share/doc/redis-intel-svs/
COPY NOTICE /usr/share/doc/redis-intel-svs/NOTICE
ENV LD_LIBRARY_PATH=/usr/local/lib/redis/intel-svs${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}
LABEL org.opencontainers.image.title="redis-intel-svs" \
      org.opencontainers.image.description="Redis 8.10.3 with Intel SVS LVQ / LeanVec (BUILD_INTEL_SVS_OPT=yes). Licensing: see /usr/share/doc/redis-intel-svs/NOTICE." \
      org.opencontainers.image.licenses="LicenseRef-RSALv2 AND LicenseRef-Intel-Simplified-Software-License"
# The official image's `redis` user (UID 999), as the redis-stack chart runs it.
USER 999
HEALTHCHECK NONE
