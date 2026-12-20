#!/usr/bin/env python3
"""slice_diff.py OLD NEW [SLICE_MIB] - which SLICE_MIB-sized slices of NEW differ from OLD.
Prints the differing slice indices (0-based, offset = index * slice) as ranges, plus totals.
A slice beyond the end of OLD counts as changed. Run with python3 -I."""
import os, sys
old, new = sys.argv[1], sys.argv[2]
sl = int(sys.argv[3] if len(sys.argv) > 3 else 32) << 20
so, sn = os.path.getsize(old), os.path.getsize(new)
n = (sn + sl - 1) // sl
diff = []
with open(old, 'rb') as fo, open(new, 'rb') as fn:
    for i in range(n):
        a, b = fo.read(sl), fn.read(sl)
        if a != b:
            diff.append(i)
rng, start = [], None
for i in diff:
    if start is None: start = prev = i
    elif i == prev + 1: prev = i
    else: rng.append((start, prev)); start = prev = i
if start is not None: rng.append((start, prev))
print('old %d bytes, new %d bytes, slice %d MiB, %d slices in new' % (so, sn, sl >> 20, n))
print('changed slices: %d (%s)' % (len(diff), ', '.join('%d' % a if a == b else '%d-%d' % (a, b) for a, b in rng) or 'none'))
for a, b in rng:
    print('  slices %d..%d = bytes %d..%d (length %d)' % (a, b, a * sl, min((b + 1) * sl, sn), min((b + 1) * sl, sn) - a * sl))
