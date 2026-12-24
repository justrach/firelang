#!/usr/bin/env python3
"""fetch_blood.py PLATFORM DIR: the released Blood tools that ours are timed against, for linux-x64, linux-arm64 or
macos-arm64. Each address has the SHA-256 of its file in it, which has to match."""
import hashlib
import io
from pathlib import Path
import sys
import tarfile
from urllib.request import urlopen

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


def main():
    platform, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    for (tool, version), files in RELEASES.items():
        digest = files[platform]
        with urlopen(f'https://anoma.ly/release/{tool}/files/{digest}/{tool}-{version}-{platform}.tar.gz', timeout=60) as f:
            data = f.read()
        assert hashlib.sha256(data).hexdigest() == digest, f'{tool}: another file than before'
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            (out / tool).write_bytes(archive.extractfile(tool).read())
        (out / tool).chmod(0o755)
        print(tool, version, platform)


if __name__ == '__main__':
    main()
