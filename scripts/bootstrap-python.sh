#!/bin/sh
# Print the path of a Python >= 3.10 to create .venv with.
#
#   sh scripts/bootstrap-python.sh [--check] PYTHON ORIGIN [VENV_PYTHON]
#
# PYTHON/ORIGIN are Make's $(PYTHON) and $(origin PYTHON). A Python chosen on the
# command line or in the environment is the only candidate. Otherwise: python3 and
# python3.1x on PATH, then an existing VENV_PYTHON, then Python 3.12 installed by
# uv into .toolchain/ (uv itself is downloaded there when it is not installed).
# Linux (including WSL2) and macOS; no sudo. --check: exit 0 if a Python can be
# provided, without downloading anything.
set -eu

check=
if [ "${1-}" = --check ]; then check=1; shift; fi
python=${1:-python3}
origin=${2:-default}
venv_python=${3-}
toolchain=$(pwd -P)/.toolchain
uv_dir=$toolchain/uv
export UV_PYTHON_INSTALL_DIR="$toolchain/python"
# Keep everything in .toolchain/: no python3.x links in ~/.local/bin.
export UV_PYTHON_INSTALL_BIN=0

usable() { "$1" -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; }

found() { [ -n "$check" ] || printf '%s\n' "$1"; exit 0; }

# The chosen Python is tried first; its path may contain spaces, so it is never word-split.
if path=$(command -v "$python" 2>/dev/null) && usable "$path"; then found "$path"; fi
case $origin in
    "command line"|environment|"environment override"|override) explicit=1 ;;
    *)
        explicit=
        for candidate in python3 python3.14 python3.13 python3.12 python3.11 python3.10; do
            if path=$(command -v "$candidate" 2>/dev/null) && usable "$path"; then found "$path"; fi
        done ;;
esac
if [ -n "$venv_python" ] && [ -x "$venv_python" ]; then found "$venv_python"; fi
[ -z "$explicit" ] || exit 1

uv=$(command -v uv 2>/dev/null || true)
if [ -z "$uv" ] && [ -x "$uv_dir/uv" ]; then uv=$uv_dir/uv; fi

target=
case $(uname -s)-$(uname -m) in
    Darwin-arm64) target=aarch64-apple-darwin ;;
    Darwin-x86_64) target=x86_64-apple-darwin ;;
    Linux-x86_64|Linux-amd64) target=x86_64-unknown-linux-gnu ;;
    Linux-aarch64|Linux-arm64) target=aarch64-unknown-linux-gnu ;;
esac

if [ -n "$check" ]; then
    [ -n "$uv" ] && exit 0
    [ -n "$target" ] && command -v curl >/dev/null 2>&1 && command -v tar >/dev/null 2>&1
    exit $?
fi

if [ -z "$uv" ]; then
    [ -n "$target" ] || { echo "No Python 3.10+ found and no uv download for $(uname -sm)." >&2; exit 1; }
    echo "No Python 3.10+ found: downloading uv into $uv_dir to install one (no sudo)." >&2
    # Downloads stay in .toolchain/uv/download and are overwritten by the next run.
    scratch=$uv_dir/download
    mkdir -p "$scratch"
    url=https://github.com/astral-sh/uv/releases/latest/download/uv-$target.tar.gz
    curl -fsSL "$url" -o "$scratch/uv.tar.gz"
    curl -fsSL "$url.sha256" -o "$scratch/uv.sha256"
    expected=$(cut -d ' ' -f 1 "$scratch/uv.sha256")
    if command -v sha256sum >/dev/null 2>&1; then
        actual=$(sha256sum "$scratch/uv.tar.gz" | cut -d ' ' -f 1)
    else
        actual=$(shasum -a 256 "$scratch/uv.tar.gz" | cut -d ' ' -f 1)
    fi
    [ "$expected" = "$actual" ] || { echo "Checksum mismatch for $url" >&2; exit 1; }
    tar -xzf "$scratch/uv.tar.gz" -C "$scratch"
    mv -f "$scratch/uv-$target/uv" "$uv_dir/uv"
    uv=$uv_dir/uv
fi

echo "Installing Python 3.12 with uv into $UV_PYTHON_INSTALL_DIR." >&2
"$uv" python install 3.12 >&2
"$uv" python find 3.12
