#!/usr/bin/env python3
"""Fetch or verify the pinned Blood CLI releases used in Fire comparisons."""
import argparse
import hashlib
import io
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

RELEASES = {
    ('bgrep', '0.1.9'): {
        'linux-x64': '329abdc0d96467cb97d56cbfdc4f8c64dff051c97ae284deccbf1e81ac6d37fb',
        'linux-arm64': 'ed2705dd278fcbf027e82de9860c0a25935fba0586cabb504ddf240d2f95bea4',
        'macos-arm64': 'dee688d0274f37107aac96eafc5f37cba7df2dbac00aa06e11bc685c518c37d1'},
    ('bfd', '0.1.5'): {
        'linux-x64': '24678737810d733349fb859d10bc9365d0c903a0b89f4a674df3fc1b7a86306d',
        'linux-arm64': '99146f3c0df48f9dab98eb3eb916d80a097b4d121a2afd2196fccd64c022040d',
        'macos-arm64': 'f9a70153ac93bd2ad71ae68bff830117fbd78c62e0a64cb697902459f2bd5ac7'},
    ('bdu', '0.1.3'): {
        'linux-x64': 'f71f66a55a413dc58d6f110ac93d5b9003d0582fa21769a921f28d7a392589b9',
        'linux-arm64': 'd0be544d5ee52f9c232b022215774ec83c603094146a78037a3f793f17754642',
        'macos-arm64': '6682382cf00cdbe4f873b40e0b258a0c89f85728498218e5222bca872b7f0594'},
    ('bjq', '0.1.2'): {
        'linux-x64': '8757312032b4f1be78102a0773683cab7369937d70bacd451622c1c1d7fa939e',
        'linux-arm64': '27865a29cc932edbf5f8b4791d7190de9bc5b0781dbd7b99c6d795a58f451ca5',
        'macos-arm64': 'ea9528183c53e4bb60ba76dd9eb252dc458e75fdb2a05eee6ed27a3794bd94e1'},
    ('bawk', '0.1.3'): {
        'linux-x64': '49ce3d651b142fc0a16c5d56e4fbb58f33e96eda275df0b1e77d1195aadc63b9',
        'linux-arm64': 'b20df5db23c656d6409e9eab7cb9ab3db809fa422fefafe131801a725b668d73',
        'macos-arm64': 'd47811d41c48125616fde528cb0f9cc1172ab47b4be0c96d68512afa0ab580ec'},
}


def fetch(platform, out, *, require_stable=False, verify=False):
    binaries = {}
    for (tool, version), files in RELEASES.items():
        digest = files[platform]
        base = f'https://anoma.ly/release/{tool}'
        pinned = f'{base}/files/{digest}/{tool}-{version}-{platform}.tar.gz'
        url = f'{base}/cli/stable/{platform}' if require_stable else pinned
        with urlopen(Request(url, headers={'Cache-Control': 'no-cache'}), timeout=60) as f:
            if require_stable and f.geturl() != pinned:
                raise SystemExit(f'{tool} stable release changed: expected {pinned}, got {f.geturl()}')
            data = f.read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f'{tool}: archive SHA-256 mismatch for {pinned}')
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            binaries[tool] = archive.extractfile(tool).read()
        if verify and (not (out / tool).is_file() or (out / tool).read_bytes() != binaries[tool]):
            raise SystemExit(f'{out / tool} missing or different from {pinned}')
        print(tool, version, platform, 'stable' if require_stable else 'pinned',
              pinned, 'binary_sha256=' + hashlib.sha256(binaries[tool]).hexdigest())

    # A changed pin or a failed download must not leave a mixed comparison set.
    if not verify:
        out.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=out) as tmp:
            for tool, binary in binaries.items():
                path = Path(tmp) / tool
                path.write_bytes(binary)
                path.chmod(0o755)
                path.replace(out / tool)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('platform', choices=('linux-x64', 'linux-arm64', 'macos-arm64'))
    parser.add_argument('directory', type=Path)
    parser.add_argument('--require-stable', action='store_true',
                        help='require each current stable release to match its pinned URL and digest')
    parser.add_argument('--verify', action='store_true',
                        help='compare existing executables with the downloaded releases without writing files')
    args = parser.parse_args()
    fetch(args.platform, args.directory, require_stable=args.require_stable, verify=args.verify)


if __name__ == '__main__':
    main()
