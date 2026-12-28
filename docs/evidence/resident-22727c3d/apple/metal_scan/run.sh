#!/bin/sh
set -eu
cd "$(dirname "$0")"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
xcrun -sdk macosx metal -c scan.metal -o "$work/scan.air"
xcrun -sdk macosx metallib "$work/scan.air" -o "$work/scan.metallib"
xcrun clang -arch arm64 -O3 -Wall -Wextra -Werror -fobjc-arc scan.m -framework Metal -framework Foundation -o "$work/scan"
python3 -B - "$work/test" <<'PY'
import struct,sys
with open(sys.argv[1],'wb') as f:
    def put(x): f.write(struct.pack('<I',len(x))+x)
    for n in [1,2,4,8,15,16,17,31,32,33,63,64,65,255,256,257,65536]:
        for token in (b'v0',b'v9',b'v:',b'f5',b'io',b'li',b'xx',b'v\x00',b'i;',b'"|'):
            put(b' '*(n-1)+token if n<65536 else b' '*(n-2)+token)
    for b in range(256):
        for t in (b'v',b'f',b'l',b'i',b'1',b' ',b'\xff'):
            put(15*b'x'+t+bytes([b])+b'f7')
            put(15*b'x'+bytes([b])+t+b'li')
PY
if [ "$#" -eq 1 ] && [ "$1" = check ];then
  "$work/scan" "$work/scan.metallib" -1 "$work/test" ../scans/*.bin
  exit
fi
for i in 0 1 2 3 4 5 6 7 8 9 10;do
  "$work/scan" "$work/scan.metallib" "$i" "$work/test" ../scans/*.bin
done
