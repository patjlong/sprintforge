# SprintForge wheel builder (added 2026-10-13). OPTIONAL REFERENCE ONLY since 2026-10-14: Docker Desktop is
# not usable on the laptop, so no build_usb.py step runs or needs this file. build_usb.py wheels locks with
# uv on Windows and downloads binary wheels with host pip (--platform manylinux_2_28_x86_64 and older tags);
# the only sdist it needs (antlr4-python3-runtime) is pure python and builds on Windows. Keep this file for
# the day an sdist with C code has to be built for Linux. Building it pulls ubuntu:22.04 and apt packages
# (download_manifest.json: docker-ubuntu-jammy), a download that needs Pat's yes.
#
# The box itself runs Ubuntu 26.04 (contract 10e); jammy's glibc 2.35 is older, so wheels built here run there.
# ubuntu:22.04 + uv 0.13.0 + python-build-standalone CPython 3.11.17, the same two tarballs that go on the
# stick. The build context is the stick image's tools folder, which the tools step fills from the download
# staging tree after checking each tarball against its published sha256:
#   docker build -f deploy/ubuntu/docker/build.Dockerfile \
#     --build-arg PBS_TARBALL=<cpython-3.11...install_only.tar.gz> --build-arg UV_TARBALL=<uv-...tar.gz> \
#     -t sprintforge-build:jammy deploy/ubuntu/build/stick/payload/tools
FROM ubuntu:22.04

ARG PBS_TARBALL
ARG UV_TARBALL
ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    PYTHONUTF8=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# ca-certificates for the indexes, a compiler for the few sdists that need one, zstd for the Ollama re-pack.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates build-essential zstd gzip tar \
 && rm -rf /var/lib/apt/lists/*

COPY python/${PBS_TARBALL} uv/${UV_TARBALL} /tmp/tools/
RUN mkdir -p /opt/python /opt/uv \
 && tar -xzf /tmp/tools/${PBS_TARBALL} -C /opt/python --strip-components=1 \
 && tar -xzf /tmp/tools/${UV_TARBALL} -C /opt/uv --strip-components=1 \
 && rm -rf /tmp/tools

ENV PATH=/opt/uv:/opt/python/bin:${PATH} \
    UV_PYTHON=/opt/python/bin/python3.11 \
    UV_PYTHON_DOWNLOADS=never

RUN python3.11 --version && uv --version && python3.11 -m pip --version

WORKDIR /work
