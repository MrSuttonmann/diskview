#!/bin/sh
# Build a signed apt repository from .deb files.
#
#   scripts/build-apt-repo.sh DEB_DIR OUT_DIR KEY_ID
#
# The secret key KEY_ID must already be in the GnuPG keyring.
# Needs: apt-utils, gnupg.
set -eu

if [ $# -ne 3 ]; then
    echo "usage: $0 DEB_DIR OUT_DIR KEY_ID" >&2
    exit 2
fi
debs=$1 out=$2 key=$3
pool=pool/main/d/diskview
dist=dists/stable

mkdir -p "$out/$pool"
cp "$debs"/*.deb "$out/$pool/"
gpg --batch --yes --export "$key" > "$out/diskview.gpg"
[ -s "$out/diskview.gpg" ] || { echo "key $key not found" >&2; exit 1; }
cd "$out"

# The package is architecture-independent, but apt only looks at its own architecture's index.
for arch in amd64 arm64 armhf i386 riscv64; do
    mkdir -p "$dist/main/binary-$arch"
    apt-ftparchive packages pool > "$dist/main/binary-$arch/Packages"
    gzip -9nk "$dist/main/binary-$arch/Packages"
done

release=$(mktemp)
trap 'rm -f "$release"' EXIT
apt-ftparchive \
    -o APT::FTPArchive::Release::Origin=diskview \
    -o APT::FTPArchive::Release::Label=diskview \
    -o APT::FTPArchive::Release::Suite=stable \
    -o APT::FTPArchive::Release::Codename=stable \
    -o APT::FTPArchive::Release::Components=main \
    -o "APT::FTPArchive::Release::Architectures=amd64 arm64 armhf i386 riscv64" \
    release "$dist" > "$release"
cp "$release" "$dist/Release"
chmod 644 "$dist/Release"
gpg --batch --yes --local-user "$key" --clearsign --output "$dist/InRelease" "$dist/Release"
gpg --batch --yes --local-user "$key" --armor --detach-sign --output "$dist/Release.gpg" "$dist/Release"
