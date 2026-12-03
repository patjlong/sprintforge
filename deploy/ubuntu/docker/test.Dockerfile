# SprintForge pre-box install test, profile laptop8g (plan "Pre-box test", added 2026-10-13). OPTIONAL
# REFERENCE ONLY since 2026-10-14: Docker Desktop is not usable on the laptop and no build_usb.py step needs
# this file. Building it pulls ubuntu:22.04 and apt packages (download_manifest.json: docker-ubuntu-jammy).
# Note (contract 10e): the box runs Ubuntu 26.04 with a GUI desktop, not jammy server, so this image is an
# older-glibc stand-in at best.
#
# A non-root user "sprintforge" without sudo rights, and only a server baseline plus the apt packages on
# the root-steps list. The stick image is mounted read-only like the stick:
#   docker build -f deploy/ubuntu/docker/test.Dockerfile -t sprintforge-test:jammy deploy/ubuntu/docker
#   docker run --rm -it --gpus all -v <dev root>/deploy/ubuntu/build/stick:/mnt/usb:ro \
#     -p 48443:8443 sprintforge-test:jammy
#   (inside)  bash /mnt/usb/setup.sh
# The bar is functional. This cannot cover the driver, Secure Boot, kernel, systemd, ufw, kiosk audio,
# LAN UDP, or sm_120 speed and VRAM; those are judged only on the box.
FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8

# Server baseline (python3 is stdlib only, as on the box) plus the root-steps apt set (sox and
# build-essential). zstd stays out on purpose so the tar.gz re-pack of Ollama is exercised.
# sudo is installed but the test user is not in sudoers, so root steps can only be listed, never run.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      python3 ca-certificates iproute2 pciutils procps kmod lsb-release sudo openssl \
      sox build-essential \
 && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --shell /bin/bash --uid 1000 sprintforge \
 && mkdir -p /run/user/1000 \
 && chown sprintforge:sprintforge /run/user/1000 \
 && chmod 0700 /run/user/1000

USER sprintforge
WORKDIR /home/sprintforge
ENV SF_PROFILE=laptop8g \
    SF_HOME=/home/sprintforge/sprintforge \
    XDG_RUNTIME_DIR=/run/user/1000

CMD ["bash"]
