# --- Stage 1: downloads ---
# External tools, fetched in parallel and discarded after extracting. Keeps the final image free of zip and
# tar archives and download utilities.
FROM ubuntu:24.04 AS downloads

ARG DEBIAN_FRONTEND=noninteractive
ARG EIM_VERSION=v0.7.1
# QEMU: newer than the qemu-xtensa build ESP-IDF names for IDF_VERSION ($IDF_PATH/tools/tools.json,
# esp-develop-9.2.2-20250817). That build mixes the emulated PSRAM's answer into flash reads, so a release
# image does not boot after its first boot has encrypted the flash (espressif/qemu issue 159, fixed in
# esp-develop-9.2.2-20261109).
ARG QEMU_TAG=esp-develop-9.2.2-20261109
ARG QEMU_REL=esp_develop_9.2.2_20261109
ARG QEMU_SHA256=fbc3bffa9fa71192847969a627a584aabe2e86d85bed4902a096ff06c2b8a815

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl unzip wget xz-utils ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# --- EIM CLI (ESP-IDF Install Manager) ---
RUN curl -fsSL "https://github.com/espressif/idf-im-ui/releases/download/${EIM_VERSION}/eim-cli-linux-x64.zip" \
        -o /tmp/eim-cli.zip \
    && unzip /tmp/eim-cli.zip -d /tmp/eim \
    && find /tmp/eim -name "eim" -type f -exec cp {} /usr/local/bin/eim \; \
    && chmod +x /usr/local/bin/eim \
    && rm -rf /tmp/eim-cli.zip /tmp/eim

# --- QEMU for ESP32 emulation ---
RUN wget --no-verbose \
        "https://github.com/espressif/qemu/releases/download/${QEMU_TAG}/qemu-xtensa-softmmu-${QEMU_REL}-x86_64-linux-gnu.tar.xz" \
        -O /tmp/qemu.tar.xz \
    && echo "${QEMU_SHA256} */tmp/qemu.tar.xz" | sha256sum --check --strict - \
    && tar -xf /tmp/qemu.tar.xz -C /opt \
    && rm /tmp/qemu.tar.xz

# --- Stage 2: the development image ---
FROM ubuntu:24.04

ARG DEBIAN_FRONTEND=noninteractive
ARG CONTAINER_USER=ubuntu
ARG IDF_VERSION=v5.5.2

# --- System dependencies ---
# Includes prerequisites for ESP-IDF (git, python3, cmake, ninja, etc.),
# Bluetooth/WiFi stack, and E2E testing tools.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        sudo \
        vim \
        build-essential \
        cmake \
        ninja-build \
        git \
        bash-completion \
        curl \
        python3 \
        python3-pip \
        python3-venv \
        # QEMU runtime libraries (ESP-IDF QEMU guide prerequisites)
        libgcrypt20 \
        libglib2.0-0 \
        libnuma1 \
        libpixman-1-0 \
        libsdl2-2.0-0 \
        libslirp0 \
        bluez \
        bluez-tools \
        dbus \
        dfu-util \
        libssl-dev \
        udev \
        libusb-1.0-0 \
        network-manager \
        openssh-client \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# --- User setup ---
RUN id -u "${CONTAINER_USER}" > /dev/null 2>&1 || useradd -m -s /bin/bash "${CONTAINER_USER}" \
    && echo "${CONTAINER_USER} ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/"${CONTAINER_USER}" \
    && chmod 0440 /etc/sudoers.d/"${CONTAINER_USER}"

# --- Copy artifacts from downloads stage ---
COPY --from=downloads /usr/local/bin/eim /usr/local/bin/eim
COPY --from=downloads /opt/qemu /opt/qemu

# --- Install ESP-IDF via EIM CLI ---
# EIM installs:
#   - ESP-IDF source into  -p <path>/<version>/esp-idf  → /opt/esp/<version>/esp-idf
#   - Tools & venv into    ~/.espressif/tools/           → /root/.espressif/tools/
#
# After installation we:
#   1. Move tools from /root/.espressif/tools → /opt/esp/tools  (accessible to all users)
#   2. Patch all path references (activation script + eim_idf.json)
#   3. Create convenience symlinks and wrapper scripts
#   4. Keep the EIM binary so the VS Code extension's eimPath check passes
RUN eim install \
        -p /opt/esp \
        -i "${IDF_VERSION}" \
        -t esp32s3 \
        --skip-prerequisites-check true \
    # --- Relocate tools from /root/.espressif to /opt/esp ---
    && mv /root/.espressif/tools /opt/esp/tools \
    && rmdir /root/.espressif 2>/dev/null || true \
    && sed -i "s|/root/.espressif/tools|/opt/esp/tools|g" \
        /opt/esp/tools/activate_idf_${IDF_VERSION}.sh \
        /opt/esp/tools/eim_idf.json \
        /opt/esp/tools/python/${IDF_VERSION}/venv/pyvenv.cfg \
    && find /opt/esp/tools/python/${IDF_VERSION}/venv/bin -type f \
        -exec sed -i "s|/root/.espressif/tools|/opt/esp/tools|g" {} + \
    # --- Convenience symlinks ---
    && ln -sf /opt/esp/${IDF_VERSION}/esp-idf /opt/esp/idf \
    && ln -sf /opt/esp/tools/python/${IDF_VERSION}/venv /opt/esp/python \
    && ln -sf /opt/esp/tools/activate_idf_${IDF_VERSION}.sh /opt/esp/activate.sh \
    # --- Wrapper scripts for non-interactive contexts ---
    && printf '#!/bin/sh\nexec /opt/esp/tools/python/%s/venv/bin/python3 /opt/esp/%s/esp-idf/tools/idf.py "$@"\n' \
        "${IDF_VERSION}" "${IDF_VERSION}" > /usr/local/bin/idf.py \
    && printf '#!/bin/sh\nexec /opt/esp/tools/python/%s/venv/bin/python3 /opt/esp/%s/esp-idf/components/esptool_py/esptool/esptool.py "$@"\n' \
        "${IDF_VERSION}" "${IDF_VERSION}" > /usr/local/bin/esptool.py \
    && chmod +x /usr/local/bin/idf.py /usr/local/bin/esptool.py \
    # --- Permissions & git safe directory ---
    && chmod -R a+rX /opt/esp \
    && git config --system --add safe.directory /opt/esp/${IDF_VERSION}/esp-idf

# --- Install extra Python dependencies into EIM's venv ---
# Use ESP-IDF's constraint file to prevent overwriting pinned dependencies
# (e.g. esptool) with incompatible versions pulled in by other packages.
COPY requirements.txt /tmp/
RUN . /opt/esp/python/bin/activate \
    && pip install --no-cache-dir --upgrade pip \
    # Locate the ESP-IDF constraint file by glob so this step survives
    # IDF_VERSION bumps. The file is named by the major.minor release branch
    # (e.g. espidf.constraints.v5.4.txt for IDF v5.4.x), not the patch version.
    && CONSTRAINTS="$(find /opt/esp -maxdepth 3 -name 'espidf.constraints.*.txt' | head -n1)" \
    && { [ -n "${CONSTRAINTS}" ] || { echo "ERROR: ESP-IDF constraint file not found under /opt/esp" >&2; exit 1; }; } \
    && pip install --no-cache-dir \
        -c "${CONSTRAINTS}" \
        -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# --- Optional: AWS tooling (off by default) ---
# Installs the AWS CLI v2 and boto3. Only needed when the secure boot signing
# key's master copy is kept in an S3 bucket. To turn it on, set
# "INSTALL_AWS": "true" under "build.args" in devcontainer.json and rebuild the
# container. Full guide: docs/cloud-key-storage-aws.md
ARG INSTALL_AWS=false
COPY requirements-aws.txt /tmp/
RUN case "${INSTALL_AWS}" in \
        true|false) ;; \
        *) echo "ERROR: INSTALL_AWS must be 'true' or 'false', got '${INSTALL_AWS}'" >&2; exit 1 ;; \
    esac \
    && if [ "${INSTALL_AWS}" = "true" ]; then \
        apt-get update \
        && apt-get install -y --no-install-recommends unzip \
        && rm -rf /var/lib/apt/lists/* \
        && curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o /tmp/awscliv2.zip \
        && unzip -q /tmp/awscliv2.zip -d /tmp \
        && /tmp/aws/install --install-dir /opt/aws-cli --bin-dir /usr/local/bin \
        && rm -rf /tmp/awscliv2.zip /tmp/aws \
        && . /opt/esp/python/bin/activate \
        && CONSTRAINTS="$(find /opt/esp -maxdepth 3 -name 'espidf.constraints.*.txt' | head -n1)" \
        && pip install --no-cache-dir -c "${CONSTRAINTS}" -r /tmp/requirements-aws.txt; \
    fi \
    && rm /tmp/requirements-aws.txt

# --- Format and lint tools ---
# For .githooks/pre-commit, scripts/checks/check_format.sh and scripts/checks/lint.sh, at the versions CI
# runs. clang-format is ESP-IDF's esp-clang, which for this IDF_VERSION is clang-format 19.1.2, the version
# the Format PR check pins. tests/scripts/test_check_format.py fails when the image's clang-format, this
# comment or any other place differs from that pin, so an IDF_VERSION bump that moves esp-clang must move
# the pin, this comment and every other place with it (CONTRIBUTING.md, "Dev Image"). It is the one
# clang-format here: Ubuntu's package would be a second version. ruff is pinned here. Both are linked onto
# PATH so the git hook finds them without activating the ESP-IDF environment. gitleaks, for the hook's
# secrets scan (scripts/checks/check_secrets.sh), is the release archive the Secrets PR check installs,
# checked against the same SHA-256 (.github/workflows/pr_checks.yml; tests/scripts/test_check_secrets.py
# keeps the two pins equal): a different archive fails the build. A late layer, so adding it does not
# rebuild the ESP-IDF install.
ARG RUFF_VERSION=0.17.6
ARG GITLEAKS_VERSION=8.30.1
ARG GITLEAKS_SHA256=551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb
RUN apt-get update \
    && apt-get install -y --no-install-recommends shellcheck \
    && rm -rf /var/lib/apt/lists/* \
    && set -- /opt/esp/tools/esp-clang/*/esp-clang/bin/clang-format \
    && if [ "$#" -ne 1 ] || [ ! -x "$1" ]; then \
        echo "Error: expected one executable /opt/esp/tools/esp-clang/*/esp-clang/bin/clang-format;" \
            "the pattern gave: $*" >&2; exit 1; \
    fi \
    && ln -sf "$1" /usr/local/bin/clang-format \
    && /opt/esp/python/bin/pip install --no-cache-dir "ruff==${RUFF_VERSION}" \
    && ln -sf /opt/esp/python/bin/ruff /usr/local/bin/ruff \
    && curl -sSfL --retry 3 -o /tmp/gitleaks.tar.gz \
        "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz" \
    && echo "${GITLEAKS_SHA256}  /tmp/gitleaks.tar.gz" | sha256sum --check --strict \
    && tar -xzf /tmp/gitleaks.tar.gz -C /usr/local/bin gitleaks \
    && rm /tmp/gitleaks.tar.gz

# --- PDF tools ---
# pdftotext from poppler-utils, for scripts/dev/datasheet.py: it turns a part's datasheet into text, page by
# page, and the part skill check reads the PDF the same way. A late layer, so adding it does not rebuild the
# ESP-IDF install.
RUN apt-get update \
    && apt-get install -y --no-install-recommends poppler-utils \
    && rm -rf /var/lib/apt/lists/*

# --- Environment ---
ENV LC_ALL=C.UTF-8 \
    LANG=C.UTF-8 \
    PATH="/home/ubuntu/.local/bin:/opt/qemu/bin:${PATH}"

# --- Switch to dev user ---
USER ${CONTAINER_USER}
ENV USER=${CONTAINER_USER}
WORKDIR /home/${CONTAINER_USER}

# Place eim_idf.json where the VS Code extension expects it
# (hardcoded: $HOME/.espressif/tools/eim_idf.json)
RUN mkdir -p /home/${CONTAINER_USER}/.espressif/tools \
    && cp /opt/esp/tools/eim_idf.json /home/${CONTAINER_USER}/.espressif/tools/eim_idf.json

# --- VS Code extension folder ---
# devcontainer.json keeps the extensions VS Code installs in a volume mounted here, so a rebuilt container
# does not install them again. The folder is made here, by the dev user, so the volume starts out owned by
# that user: a volume mounted on a path the image does not have is owned by root, and VS Code cannot write
# to it.
RUN mkdir -p /home/${CONTAINER_USER}/.vscode-server/extensions

# --- Shell configuration ---
RUN mkdir -p /home/${CONTAINER_USER}/.shell_history \
    && { \
        echo 'source /opt/esp/activate.sh > /dev/null 2>&1'; \
        echo 'export PATH="$HOME/.local/bin:$PATH"'; \
        echo 'export HISTFILE="$HOME/.shell_history/.bash_history"'; \
        echo 'export HISTSIZE=10000'; \
        echo 'export HISTFILESIZE=20000'; \
    } >> /home/${CONTAINER_USER}/.bashrc

# --- Entrypoint ---
# A plain `docker run <image> <command>` gets the ESP-IDF environment from here. That is how CI starts this
# image (scripts/dev/dev_image.py). The dev container does not run it: the Dev Containers tooling starts the
# container with an entrypoint of its own, and a terminal there gets the same environment from ~/.bashrc
# above. The script is the argument of `bash -c` and not a file, because activate.sh only loads when $0 is
# a shell.
ENTRYPOINT ["/bin/bash", "-c", "source /opt/esp/activate.sh > /dev/null || { echo 'Error: the ESP-IDF environment did not load (/opt/esp/activate.sh).' >&2; exit 1; }; exec \"$@\"", "bash"]
CMD ["/bin/bash"]
