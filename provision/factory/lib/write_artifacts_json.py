#!/usr/bin/env python3
"""write_artifacts_json.py OUT ART SLOT PROFILE [UNIT_ID]

Writes ART/artifacts.json in the flasher's schema (provision/flash/FACTORY_INTERFACE.md,
"clip-total3-artifacts/1") from the files in ART, then hard-links every flashable image plus
SHA256SUMS, artifacts.manifest and artifacts.json into OUT, so the flasher finds them in <out>
(preferred artifacts.json, or the conventional names) while ART keeps the complete set.
Run with python3 -I.
"""
import hashlib
import json
import os
import sys


def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def main():
    out, art, slot, profile = sys.argv[1:5]
    unit_id = sys.argv[5] if len(sys.argv) > 5 and sys.argv[5] else None
    sums = {}
    for line in open(os.path.join(art, 'SHA256SUMS')):
        h, n = line.split(None, 1)
        sums[n.strip().lstrip('*')] = h

    def entry(name):
        p = os.path.join(art, name)
        if not os.path.exists(p):
            sys.exit('missing artifact %s' % p)
        h = sums.get(name) or sha(p)
        return {'file': name, 'sha256': h, 'bytes': os.path.getsize(p)}

    images = {'super': entry('super.img')}
    other = 'a' if slot == 'b' else 'b'
    # the other slot's vbmetas are absent only when that slot was never used (all zeros in the backup)
    have_other = [os.path.exists(os.path.join(art, '%s_%s.img' % (v, other))) for v in ('vbmeta', 'vbmeta_system', 'vbmeta_vendor')]
    if any(have_other) and not all(have_other):
        sys.exit('slot _%s has some vbmeta images but not all: refusing' % other)
    empty_slot = None if all(have_other) else other
    vb_slots = (slot,) if empty_slot else (slot, other)
    for v in ('vbmeta', 'vbmeta_system', 'vbmeta_vendor'):
        for s in vb_slots:
            images['%s_%s' % (v, s)] = entry('%s_%s.img' % (v, s))
    images['misc'] = entry('misc.img')
    images['init_boot'] = entry('init_boot_%s.img' % slot)
    logos = [s for s in (slot, other) if os.path.exists(os.path.join(art, 'logo_%s.img' % s))]
    if logos == [other] or (len(logos) == 1 and not empty_slot):
        sys.exit('only logo_%s.img exists: the factory writes the logo of every used slot or none' % logos[0])
    for s in logos:                    # optional (build --logo): the LK boot logo of both slots
        images['logo_%s' % s] = entry('logo_%s.img' % s)
    doc = {
        'schema': 'clip-total3-artifacts/1',
        'slot': slot,
        'profile': profile,
        'images': images,
        'super_sparse': entry('super.sparse.img'),
        'super_write_bytes': images['super']['bytes'],
        'fastbootd': {'logical': [dict(name='system', **entry('system.img')),
                                  ]},
        'system_sparse': entry('system.sparse.img'),
        'write_order': ['%s_%s' % (v, s) for s in vb_slots for v in ('vbmeta', 'vbmeta_system', 'vbmeta_vendor')]
                       + ['init_boot', 'super'] + ['logo_%s' % s for s in logos] + ['misc'],
        'empty_slot': empty_slot,
        'manifest': 'artifacts.manifest',
    }
    if unit_id:
        doc['unit_id'] = unit_id
    tmp = os.path.join(art, 'artifacts.json.tmp')
    with open(tmp, 'w') as f:
        json.dump(doc, f, indent=1)
        f.write('\n')
    os.replace(tmp, os.path.join(art, 'artifacts.json'))
    # hard links into OUT (same filesystem; no extra space)
    names = sorted(set([e['file'] for e in images.values()] +
                       ['super.sparse.img', 'system.img', 'system.sparse.img',
                        'SHA256SUMS', 'artifacts.manifest', 'artifacts.json']))
    if os.path.realpath(out) != os.path.realpath(art):
        for n in names:
            dst = os.path.join(out, n)
            if os.path.lexists(dst):
                os.unlink(dst)
            try:
                os.link(os.path.join(art, n), dst)
            except OSError:
                os.symlink(os.path.join('artifacts', n), dst)
    print('artifacts.json: %d images, slot %s, profile %s; linked into %s: %s' % (
        len(images), slot, profile, out, ' '.join(names)))


if __name__ == '__main__':
    main()
