#!/usr/bin/env python3
"""factory.py - offline helpers for the Clip Total 3 (Kozen K1352 / MT6768) image factory.

Never touches a device. Reads unit backups read-only; writes only to the paths it is given.
Run with `python3 -I factory.py <command> ...`.

Commands
  gpt BACKUP_DIR                         parse gpt.bin, check every <name>.bin length -> TSV on stdout
  sums BACKUP_DIR                        verify BACKUP_DIR/SHA256SUMS if present
  lp SUPER [--slot N] [--all]            parse LP metadata (geometry, header, partitions+extents) -> JSON
  avbcheck DIR                           verify DIR/vbmeta.img and its chains descriptor by descriptor
                                         (partition images as DIR/<partition>.img) -> JSON
  vbmeta-flags IN OUT [--flags 3]        copy IN to OUT with the AVB header flags (BE u32 @120) set
  misc IN OUT --slot a|b [--diff FILE]   factory-fresh misc for SLOT (see misc_patch())
  misc-decode FILE                       decode the misc regions we care about -> JSON
  initboot IMG                           Magisk/root detection for an init_boot image -> JSON
  seccfg FILE                            decode MTK seccfg v4 header -> JSON
  logo STOCK OUT (--png PNG [--bg C] | --stock) [--size WxH] [--preview PNG]
                                         LK boot logo partition: STOCK (the unit's own logo_<s>.bin)
                                         with the boot-logo entries replaced by PNG -> OUT (+ JSON)
"""
import argparse
import binascii
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import lzma
import gzip
import os
import re
import struct
import subprocess
import sys
import tempfile
import zlib

SECTOR = 512


def die(msg):
    sys.stderr.write('ERROR: %s\n' % msg)
    sys.exit(1)


def sha256_file(path, length=None):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        left = length
        while True:
            n = 1 << 20 if left is None else min(1 << 20, left)
            if n == 0:
                break
            b = f.read(n)
            if not b:
                break
            h.update(b)
            if left is not None:
                left -= len(b)
    return h.hexdigest()


# ------------------------------------------------------------------------------------- GPT
def parse_gpt(path):
    d = open(path, 'rb').read()
    ss = None
    for cand in (512, 4096):
        if d[cand:cand + 8] == b'EFI PART':
            ss = cand
            break
    if ss is None:
        die('%s: no GPT header at LBA1' % path)
    h = d[ss:ss + 92]
    hdr_size = struct.unpack('<I', h[12:16])[0]
    hdr_crc = struct.unpack('<I', h[16:20])[0]
    calc = binascii.crc32(h[:16] + b'\0\0\0\0' + h[20:hdr_size]) & 0xffffffff
    elba, n, esz = struct.unpack('<QII', h[72:88])
    ents_crc = struct.unpack('<I', h[88:92])[0]
    need = elba * ss + n * esz
    if len(d) < elba * ss + 1:
        die('%s: too short for the entry array' % path)
    ents = d[elba * ss: elba * ss + n * esz]
    out = {'sector_size': ss, 'header_crc_ok': hdr_crc == calc, 'entries_crc_ok': None,
           'file_bytes': len(d), 'partitions': []}
    if len(d) >= need:
        out['entries_crc_ok'] = (binascii.crc32(ents) & 0xffffffff) == ents_crc
    for i in range(n):
        e = ents[i * esz:(i + 1) * esz]
        if len(e) < esz:
            # mtkclient's 33-sector gpt.bin: the tail entries are not in the file. They must be empty.
            break
        if e[:16] == b'\0' * 16:
            continue
        first, last = struct.unpack('<QQ', e[32:48])
        name = e[56:128].decode('utf-16le').rstrip('\0')
        out['partitions'].append({'name': name, 'first_lba': first, 'last_lba': last,
                                  'bytes': (last - first + 1) * ss})
    return out


def cmd_gpt(a):
    g = parse_gpt(os.path.join(a.backup, 'gpt.bin'))
    bad = 0
    print('#name\tfirst_lba\tbytes\tfile_bytes\tstatus')
    for p in g['partitions']:
        f = os.path.join(a.backup, p['name'] + '.bin')
        if os.path.exists(f):
            fl = os.path.getsize(f)
            if fl == p['bytes']:
                st = 'ok'
            elif p['name'] == 'super' and fl < p['bytes']:
                st = 'partial'
            else:
                st = 'SIZE_MISMATCH'
                bad += 1
        else:
            fl, st = '-', 'absent'
        print('%s\t%d\t%d\t%s\t%s' % (p['name'], p['first_lba'], p['bytes'], fl, st))
    print('#sector_size=%d header_crc_ok=%s entries_crc_ok=%s' % (
        g['sector_size'], g['header_crc_ok'], g['entries_crc_ok']))
    if not g['header_crc_ok']:
        bad += 1
    sys.exit(1 if bad else 0)


def cmd_sums(a):
    p = os.path.join(a.backup, 'SHA256SUMS')
    if not os.path.exists(p):
        print('SHA256SUMS absent (not verified)')
        return
    bad = 0
    n = 0
    for line in open(p):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        want, name = line.split(None, 1)
        name = name.lstrip('*')
        if '/' in name or name.startswith('.'):
            die('SHA256SUMS: refusing path %r' % name)
        got = sha256_file(os.path.join(a.backup, name))
        n += 1
        if got != want.lower():
            print('MISMATCH %s' % name)
            bad += 1
    print('SHA256SUMS: %d files checked, %d mismatches' % (n, bad))
    sys.exit(1 if bad else 0)


# ------------------------------------------------------------------------------------- LP metadata
LP_GEOMETRY_MAGIC = 0x616c4467
LP_HEADER_MAGIC = 0x414C5030
LP_RESERVED = 4096
LP_GEOMETRY_SIZE = 4096
ATTRS = {1: 'readonly', 2: 'slot_suffixed', 4: 'updated', 8: 'disabled'}


def lp_read(path, slot=0):
    with open(path, 'rb') as f:
        f.seek(LP_RESERVED)
        g = f.read(LP_GEOMETRY_SIZE)
        magic, gsize = struct.unpack('<II', g[:8])
        if magic != LP_GEOMETRY_MAGIC:
            die('%s: no LP geometry magic' % path)
        gsum = g[8:40]
        chk = g[:8] + b'\0' * 32 + g[40:gsize]
        if hashlib.sha256(chk).digest() != gsum:
            die('%s: LP geometry checksum mismatch' % path)
        max_size, slot_count, lbs = struct.unpack('<III', g[40:52])
        if slot >= slot_count:
            die('slot %d >= metadata slot count %d' % (slot, slot_count))
        off = LP_RESERVED + 2 * LP_GEOMETRY_SIZE + slot * max_size
        f.seek(off)
        m = f.read(max_size)
    magic, major, minor, hsize = struct.unpack('<IHHI', m[:12])
    if magic != LP_HEADER_MAGIC:
        die('%s: no LP header magic in metadata slot %d' % (path, slot))
    hsum = m[12:44]
    if hashlib.sha256(m[:12] + b'\0' * 32 + m[44:hsize]).digest() != hsum:
        die('%s: LP header checksum mismatch (slot %d)' % (path, slot))
    tables_size = struct.unpack('<I', m[44:48])[0]
    tsum = m[48:80]
    tables = m[hsize:hsize + tables_size]
    if hashlib.sha256(tables).digest() != tsum:
        die('%s: LP tables checksum mismatch (slot %d)' % (path, slot))

    def tdesc(o):
        return struct.unpack('<III', m[o:o + 12])
    pt, et, gt, bt = tdesc(80), tdesc(92), tdesc(104), tdesc(116)
    flags = struct.unpack('<I', m[128:132])[0] if hsize >= 132 else 0

    def rows(t):
        o, n, sz = t
        return [tables[o + i * sz: o + (i + 1) * sz] for i in range(n)]
    extents = []
    for r in rows(et):
        ns, ttype, tdata, tsrc = struct.unpack('<QIQI', r[:24])
        extents.append({'num_sectors': ns, 'type': 'linear' if ttype == 0 else 'zero' if ttype == 1 else ttype,
                        'start_sector': tdata, 'source': tsrc})
    groups = []
    for r in rows(gt):
        name = r[:36].split(b'\0')[0].decode()
        gflags, maxsz = struct.unpack('<IQ', r[36:48])
        groups.append({'name': name, 'flags': gflags, 'maximum_size': maxsz})
    parts = []
    for r in rows(pt):
        name = r[:36].split(b'\0')[0].decode()
        attrs, fe, ne, gi = struct.unpack('<IIII', r[36:52])
        ex = extents[fe:fe + ne]
        parts.append({'name': name, 'attributes': [v for k, v in ATTRS.items() if attrs & k],
                      'group': groups[gi]['name'], 'extents': ex,
                      'bytes': sum(e['num_sectors'] for e in ex) * SECTOR})
    bdevs = []
    for r in rows(bt):
        fls, align, aoff, size = struct.unpack('<QIIQ', r[:24])
        name = r[24:60].split(b'\0')[0].decode()
        bflags = struct.unpack('<I', r[60:64])[0]
        bdevs.append({'name': name, 'first_logical_sector': fls, 'alignment': align,
                      'alignment_offset': aoff, 'size': size, 'flags': bflags})
    used_end = 0
    for p in parts:
        for e in p['extents']:
            if e['type'] == 'linear':
                used_end = max(used_end, (e['start_sector'] + e['num_sectors']) * SECTOR)
    return {'file': path, 'slot': slot, 'geometry': {'metadata_max_size': max_size,
            'metadata_slot_count': slot_count, 'logical_block_size': lbs},
            'version': '%d.%d' % (major, minor), 'header_flags': flags,
            'virtual_ab': bool(flags & 1), 'groups': groups, 'partitions': parts,
            'block_devices': bdevs, 'used_end_bytes': used_end}


def cmd_lp(a):
    if a.all:
        first = lp_read(a.super, 0)
        out = [first] + [lp_read(a.super, s) for s in range(1, first['geometry']['metadata_slot_count'])]
    else:
        out = lp_read(a.super, a.slot)
    json.dump(out, sys.stdout, indent=1)
    print()


# ------------------------------------------------------------------------------------- AVB
def load_avbtool():
    path = '/usr/bin/avbtool'
    for cand in (os.environ.get('AVBTOOL'), '/usr/bin/avbtool', '/usr/local/bin/avbtool'):
        if cand and os.path.exists(cand):
            path = cand
            break
    loader = importlib.machinery.SourceFileLoader('avbtool_mod', path)
    spec = importlib.util.spec_from_loader('avbtool_mod', loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def avb_check(d, top='vbmeta'):
    """Verify DIR/<top>.img and every descriptor, one by one, following chain descriptors to
    DIR/<chain>.img. Returns a list of result dicts; nothing aborts on the first failure."""
    avb = load_avbtool()
    tool = avb.Avb()
    results = []
    quiet = io.StringIO()

    def parse(img_name, expected_key=None, level=0):
        path = os.path.join(d, img_name + '.img')
        if not os.path.exists(path):
            results.append({'item': img_name, 'kind': 'vbmeta', 'ok': False, 'detail': 'image missing'})
            return
        image = avb.ImageHandler(path, read_only=True)
        try:
            footer, header, descriptors, _ = tool._parse_image(image)
        except Exception as e:  # not a vbmeta image (e.g. zeroed)
            results.append({'item': img_name, 'kind': 'vbmeta', 'ok': False, 'detail': 'unparseable: %s' % e})
            return
        off = footer.vbmeta_offset if footer else 0
        image.seek(off)
        blob = image.read(header.SIZE + header.authentication_data_block_size + header.auxiliary_data_block_size)
        sig_ok = bool(avb.verify_vbmeta_signature(header, blob))
        ko = avb.AvbVBMetaHeader.SIZE + header.authentication_data_block_size + header.public_key_offset
        key = blob[ko:ko + header.public_key_size]
        key_ok = None if expected_key is None else (key == expected_key)
        results.append({'item': img_name, 'kind': 'vbmeta', 'ok': sig_ok and key_ok is not False,
                        'signature_ok': sig_ok, 'chain_key_ok': key_ok, 'flags': header.flags,
                        'descriptors': len(descriptors), 'footer': bool(footer),
                        'pubkey_sha1': hashlib.sha1(key).hexdigest() if key else None})
        for desc in descriptors:
            if isinstance(desc, avb.AvbChainPartitionDescriptor):
                parse(desc.partition_name, desc.public_key, level + 1)
            elif isinstance(desc, (avb.AvbHashDescriptor, avb.AvbHashtreeDescriptor)):
                kind = 'hash' if isinstance(desc, avb.AvbHashDescriptor) else 'hashtree'
                name = desc.partition_name
                ipath = os.path.join(d, name + '.img')
                if name and not os.path.exists(ipath):
                    results.append({'item': name, 'kind': kind, 'ok': None, 'detail': 'image not provided',
                                    'in': img_name, 'image_size': desc.image_size})
                    continue
                old = sys.stdout
                sys.stdout = quiet
                try:
                    ok = bool(desc.verify(d, '.img', {}, image, False))
                    detail = ''
                except Exception as e:
                    ok, detail = False, str(e)
                finally:
                    sys.stdout = old
                results.append({'item': name or img_name, 'kind': kind, 'ok': ok, 'detail': detail,
                                'in': img_name, 'image_size': desc.image_size})
            elif isinstance(desc, avb.AvbPropertyDescriptor):
                if desc.key.endswith('.fingerprint'):
                    results.append({'item': desc.key, 'kind': 'prop', 'ok': None,
                                    'value': desc.value.decode(errors='replace') if isinstance(desc.value, bytes) else desc.value,
                                    'in': img_name})
    parse(top)
    return results


def cmd_avbcheck(a):
    json.dump(avb_check(a.dir, a.top), sys.stdout, indent=1)
    print()


def cmd_vbmeta_flags(a):
    d = bytearray(open(a.inp, 'rb').read())
    if d[:4] != b'AVB0':
        die('%s: no AVB0 magic at offset 0' % a.inp)
    old = struct.unpack('>I', d[120:124])[0]
    d[120:124] = struct.pack('>I', a.flags)
    tmp = a.out + '.tmp'
    open(tmp, 'wb').write(d)
    os.replace(tmp, a.out)
    print(json.dumps({'in': a.inp, 'out': a.out, 'flags_before': old, 'flags_after': a.flags,
                      'bytes': len(d)}))


# ------------------------------------------------------------------------------------- misc
BOOT_CTRL_MAGIC = 0x42414342
VAB_MAGIC = 0x56740AB0
MERGE_NAMES = {0: 'NONE', 1: 'UNKNOWN', 2: 'SNAPSHOTTED', 3: 'MERGING', 4: 'CANCELLED'}


def misc_decode(d):
    bm = d[:2048]

    def s(b):
        return b.split(b'\0')[0].decode('latin-1')
    bc = d[0x800:0x820]
    magic = struct.unpack('<I', bc[4:8])[0]
    slots = []
    for i in range(4):
        v = struct.unpack('<H', bc[12 + 2 * i:14 + 2 * i])[0]
        slots.append({'priority': v & 0xf, 'tries_remaining': (v >> 4) & 7, 'successful_boot': (v >> 7) & 1,
                      'verity_corrupted': (v >> 8) & 1})
    crc = struct.unpack('<I', bc[28:32])[0]
    v = d[0x8000:0x8040]
    return {
        'bootloader_message': {'command': s(bm[0:32]), 'status': s(bm[32:64]),
                               'recovery': s(bm[64:832])[:200], 'stage': s(bm[832:864]),
                               'nonzero': any(bm)},
        'bootloader_control': {'slot_suffix': s(bc[0:4]), 'magic_ok': magic == BOOT_CTRL_MAGIC,
                               'version': bc[8], 'nb_slot': bc[9] & 7, 'recovery_tries': (bc[9] >> 3) & 7,
                               'merge_status': MERGE_NAMES.get(bc[10] & 7, bc[10] & 7),
                               'slots': slots[:2],
                               'crc_ok': crc == (binascii.crc32(bc[:28]) & 0xffffffff)},
        'virtual_ab_message': {'version': v[0], 'magic_ok': struct.unpack('<I', v[1:5])[0] == VAB_MAGIC,
                               'merge_status': MERGE_NAMES.get(v[5], v[5]), 'source_slot': v[6]},
        'mtk_ota_flag_0x1000': struct.unpack('<I', d[0x1000:0x1004])[0],
    }


def misc_patch(d, slot, successful):
    """Return a factory-fresh misc:
       0x000..0x7FF  bootloader_message zeroed (command, status, recovery args, stage)
       0x800..0x81F  bootloader_control: suffix _<slot>, magic BCAB, v1, nb_slot 2, recovery tries 0,
                     merge NONE; chosen slot priority 15 / tries 7 / successful=<successful>;
                     other slot priority 0 / tries 0 / unsuccessful (it holds no partitions); crc32
       0x1000        MTK ota-pass flag (u32) = 0
       0x8000..0x803F misc_virtual_ab_message v2: merge_status NONE, source_slot = chosen slot
       everything else is kept byte for byte."""
    d = bytearray(d)
    if len(d) < 0x8040:
        die('misc too small')
    idx = {'a': 0, 'b': 1}[slot]
    d[0:0x800] = b'\0' * 0x800
    bc = bytearray(32)
    bc[0:4] = ('_' + slot).encode() + b'\0\0'
    bc[4:8] = struct.pack('<I', BOOT_CTRL_MAGIC)
    bc[8] = 1                       # BOOT_CTRL_VERSION
    bc[9] = 2 | (0 << 3)            # nb_slot=2, recovery_tries_remaining=0
    bc[10] = 0                      # merge_status NONE
    bc[11] = 0
    for i in range(2):
        if i == idx:
            v = 15 | (7 << 4) | ((1 if successful else 0) << 7)
        else:
            v = 0
        bc[12 + 2 * i:14 + 2 * i] = struct.pack('<H', v)
    bc[28:32] = struct.pack('<I', binascii.crc32(bytes(bc[:28])) & 0xffffffff)
    d[0x800:0x820] = bc
    d[0x1000:0x1004] = b'\0\0\0\0'
    v = bytearray(64)
    v[0] = 2
    v[1:5] = struct.pack('<I', VAB_MAGIC)
    v[5] = 0
    v[6] = idx
    d[0x8000:0x8040] = v
    return bytes(d)


def cmd_misc(a):
    src = open(a.inp, 'rb').read()
    new = misc_patch(src, a.slot, not a.unsuccessful)
    tmp = a.out + '.tmp'
    open(tmp, 'wb').write(new)
    os.replace(tmp, a.out)
    before, after = misc_decode(src), misc_decode(new)
    lines = ['misc %s -> %s (%d bytes), chosen slot _%s' % (a.inp, a.out, len(new), a.slot), '',
             'decoded BEFORE: ' + json.dumps(before), 'decoded AFTER:  ' + json.dumps(after), '',
             'changed byte ranges (offset: before -> after):']
    i, n = 0, len(src)
    while i < n:
        if src[i] != new[i]:
            j = i
            while j < n and (src[j] != new[j] or (j + 1 < n and src[j + 1] != new[j + 1])):
                j += 1
            lines.append('  0x%05x..0x%05x: %s -> %s' % (i, j, src[i:j].hex()[:96], new[i:j].hex()[:96]))
            i = j
        else:
            i += 1
    txt = '\n'.join(lines) + '\n'
    if a.diff:
        open(a.diff, 'w').write(txt)
    sys.stdout.write(txt)


def cmd_misc_decode(a):
    print(json.dumps(misc_decode(open(a.file, 'rb').read()), indent=1))


# ------------------------------------------------------------------------------------- init_boot
def decompress_ramdisk(b):
    if b[:4] == b'\x02\x21\x4c\x18':   # lz4 legacy
        with tempfile.TemporaryDirectory() as t:
            i, o = os.path.join(t, 'r.lz4'), os.path.join(t, 'r.cpio')
            open(i, 'wb').write(b)
            subprocess.run(['lz4', '-d', '-q', '-f', i, o], check=True)
            return open(o, 'rb').read(), 'lz4-legacy'
    if b[:2] == b'\x1f\x8b':
        return gzip.decompress(b), 'gzip'
    if b[:6] == b'\xfd7zXZ\x00':
        return lzma.decompress(b), 'xz'
    if b[:6] in (b'070701', b'070702'):
        return b, 'none'
    return None, 'unknown(%s)' % b[:4].hex()


def cpio_names(c):
    names, o = [], 0
    while o + 110 <= len(c):
        if c[o:o + 6] not in (b'070701', b'070702'):
            break
        namesize = int(c[o + 94:o + 102], 16)
        filesize = int(c[o + 54:o + 62], 16)
        name = c[o + 110:o + 110 + namesize - 1].decode(errors='replace')
        o = (o + 110 + namesize + 3) & ~3
        o = (o + filesize + 3) & ~3
        if name == 'TRAILER!!!':
            # concatenated cpio archives (vendor ramdisk fragments): keep scanning
            while o < len(c) and c[o:o + 6] not in (b'070701', b'070702'):
                o += 1
            continue
        names.append(name)
    return names


def cmd_initboot(a):
    img = open(a.img, 'rb').read()
    res = {'image': a.img, 'sha256': hashlib.sha256(img).hexdigest()}
    if img[:8] != b'ANDROID!':
        res.update({'ok': False, 'verdict': 'not an Android boot image'})
        print(json.dumps(res, indent=1))
        sys.exit(2)
    hv = struct.unpack('<I', img[40:44])[0]
    res['header_version'] = hv
    if hv < 3:
        res.update({'ok': False, 'verdict': 'unexpected header version %d' % hv})
        print(json.dumps(res, indent=1))
        sys.exit(2)
    kernel_size, ramdisk_size = struct.unpack('<II', img[8:16])
    page = 4096
    roff = page + ((kernel_size + page - 1) // page) * page
    rd = img[roff:roff + ramdisk_size]
    cpio, comp = decompress_ramdisk(rd)
    res.update({'kernel_size': kernel_size, 'ramdisk_size': ramdisk_size, 'ramdisk_compression': comp})
    if cpio is None:
        res.update({'ok': False, 'verdict': 'cannot decompress ramdisk'})
        print(json.dumps(res, indent=1))
        sys.exit(2)
    names = cpio_names(cpio)
    markers = [n for n in names if n.startswith('.backup') or n.startswith('overlay.d') or
               'magisk' in n.lower() or n in ('init.real', 'sbin/magisk')]
    init_blob_magisk = b'MagiskInit' in cpio or b'magiskinit' in cpio or b'.backup/.magisk' in cpio
    res.update({'entries': len(names), 'magisk_markers': markers[:40], 'magiskinit_strings': init_blob_magisk,
                'has_backup_magisk': '.backup/.magisk' in names})
    res['ok'] = not markers and not init_blob_magisk
    res['verdict'] = 'stock (no Magisk markers)' if res['ok'] else 'MAGISK/patched: refuse'
    print(json.dumps(res, indent=1))
    sys.exit(0 if res['ok'] else 3)


# ------------------------------------------------------------------------------------- seccfg
def cmd_seccfg(a):
    d = open(a.file, 'rb').read(0x40)
    out = {'magic': d[0:4].hex(), 'version': struct.unpack('<I', d[4:8])[0],
           'lock_state': struct.unpack('<I', d[0xc:0x10])[0],
           'dmverity_flag_0x10': struct.unpack('<I', d[0x10:0x14])[0]}
    out['note'] = ('lock_state 3 = unlocked; +0x10 must be 0 (LK dm-verity flag). '
                   'The factory never writes seccfg; the flasher owns that step.')
    print(json.dumps(out))


# ------------------------------------------------------------------------------------- boot logo
# LK draws the power-on logo from logo_<slot> (docs/STATUS.md §3.27). Layout = the standard MTK logo.bin:
#   [0x200 MTK image header: magic 0x58881688, dsize, name "logo", ext magic 0x58891689, align 0x10]
#   [payload (dsize bytes): u32 count, u32 total (= dsize), u32 offset[count] (from the payload start),
#    then `count` zlib streams (level 9), each one raw 32-bit BGRA, opaque]
#   [zeros to `align`][MTK-header blocks cert1, cert2: the OEM signature. LK skips the check while seccfg
#    is unlocked (lock_state 3); it does not match a new payload]  [zeros to the end of the partition]
# Entry 0 is the power-on logo; entry 38 is a byte-identical copy (MTK's kernel-logo slot). The repack
# replaces every entry equal to entry 0 and keeps everything else of the unit's own image.
LOGO_MAGIC, LOGO_EXT_MAGIC, LOGO_HDR = 0x58881688, 0x58891689, 0x200
LOGO_ZLEVEL = 9        # the stock streams are level 9 (78 da): recompressing a stock entry gives it back exactly
LK_LOGO_MAX = 0x1000000            # LK: "logo_size <= (0x1000000)"


def logo_parse(d):
    """Split a logo partition image. ValueError if it is not the MTK logo layout."""
    if len(d) < LOGO_HDR or struct.unpack_from('<I', d, 0)[0] != LOGO_MAGIC:
        raise ValueError('no MTK image header (magic 0x58881688)')
    dsize = struct.unpack_from('<I', d, 4)[0]
    if d[8:0x28].rstrip(b'\0') != b'logo':
        raise ValueError('MTK header name is %r, not logo' % d[8:0x28].rstrip(b'\0'))
    ext, hsize, _ver, _typ, _end, align = struct.unpack_from('<6I', d, 0x30)
    if ext != LOGO_EXT_MAGIC or hsize != LOGO_HDR or not align or align & (align - 1) or align > 4096:
        raise ValueError('unexpected extended header (magic 0x%x, size 0x%x, align %d)' % (ext, hsize, align))
    pay = d[LOGO_HDR:LOGO_HDR + dsize]
    if len(pay) != dsize or dsize < 12:
        raise ValueError('payload truncated (dsize %d, image %d bytes)' % (dsize, len(d)))
    count, total = struct.unpack_from('<II', pay, 0)
    if total != dsize or not 1 <= count <= 4096 or 8 + 4 * count >= dsize:
        raise ValueError('bad entry table (count %d, total %d, dsize %d)' % (count, total, dsize))
    offs = list(struct.unpack_from('<%dI' % count, pay, 8)) + [total]
    if offs[0] != 8 + 4 * count or any(offs[i] >= offs[i + 1] for i in range(count)):
        raise ValueError('entry offsets do not increase from the end of the table')
    t0 = -(-(LOGO_HDR + dsize) // align) * align
    off = t0
    while off + LOGO_HDR <= len(d) and struct.unpack_from('<I', d, off)[0] == LOGO_MAGIC:
        off = -(-(off + LOGO_HDR + struct.unpack_from('<I', d, off + 4)[0]) // align) * align
    if off > len(d):
        raise ValueError('a signature block runs past the end of the image')
    return {'header': d[:LOGO_HDR], 'dsize': dsize, 'align': align, 'end': off,
            'blobs': [pay[offs[i]:offs[i + 1]] for i in range(count)],
            'pad': d[LOGO_HDR + dsize:t0], 'trailer': d[t0:off], 'tail_zero': d.count(0, off) == len(d) - off}


def logo_inflate(blob):
    z = zlib.decompressobj()
    raw = z.decompress(blob)
    if not z.eof or z.unused_data:
        raise ValueError('entry is not exactly one complete zlib stream')
    return raw


def logo_build(stock, replace, part_size):
    """STOCK with the entries in REPLACE ({index: raw BGRA}) recompressed; every other entry, the header
    (but dsize), the signature trailer and the zero tail kept. Returns exactly PART_SIZE bytes."""
    p = logo_parse(stock)
    done = {}
    blobs = []
    for i, b in enumerate(p['blobs']):
        if i in replace:
            k = id(replace[i])
            if k not in done:
                done[k] = zlib.compress(replace[i], LOGO_ZLEVEL)
            b = done[k]
        blobs.append(b)
    offs, cur = [], 8 + 4 * len(blobs)
    for b in blobs:
        offs.append(cur)
        cur += len(b)
    pay = struct.pack('<II', len(blobs), cur) + struct.pack('<%dI' % len(blobs), *offs) + b''.join(blobs)
    if len(pay) > LK_LOGO_MAX:
        raise ValueError('logo payload %d bytes exceeds LK\'s limit 0x%x' % (len(pay), LK_LOGO_MAX))
    hdr = bytearray(p['header'])
    struct.pack_into('<I', hdr, 4, len(pay))
    img = bytes(hdr) + pay
    img += bytes(-len(img) % p['align']) + p['trailer']
    if len(img) > part_size:
        raise ValueError('new logo image is %d bytes, the partition holds %d' % (len(img), part_size))
    return img + bytes(part_size - len(img))


def png_read(path):
    """Minimal stdlib PNG decoder: greyscale (1-16 bit), grey+alpha, RGB, RGBA (8/16 bit), palette
    (1-8 bit, tRNS alpha); non-interlaced only. Returns (width, height, RGBA bytes)."""
    d = open(path, 'rb').read()
    if d[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError('%s is not a PNG file' % path)
    pos, ihdr, plte, trns, idat = 8, None, None, None, []
    while pos + 12 <= len(d):
        ln, typ = struct.unpack('>I4s', d[pos:pos + 8])
        body, crc = d[pos + 8:pos + 8 + ln], d[pos + 8 + ln:pos + 12 + ln]
        if len(body) != ln or len(crc) != 4 or binascii.crc32(typ + body) & 0xffffffff != struct.unpack('>I', crc)[0]:
            raise ValueError('PNG chunk %s is truncated or fails its CRC' % typ.decode('ascii', 'replace'))
        pos += 12 + ln
        if typ == b'IHDR':
            ihdr = struct.unpack('>IIBBBBB', body)
        elif typ == b'PLTE':
            plte = body
        elif typ == b'tRNS':
            trns = body
        elif typ == b'IDAT':
            idat.append(body)
        elif typ == b'IEND':
            break
    if not ihdr or not idat:
        raise ValueError('PNG has no IHDR or no image data')
    w, h, bd, ct, _comp, _flt, il = ihdr
    if il:
        raise ValueError('interlaced PNG: save it again without interlacing')
    chans = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ct)
    if chans is None or bd not in ((1, 2, 4, 8, 16) if ct == 0 else (1, 2, 4, 8) if ct == 3 else (8, 16)):
        raise ValueError('unsupported PNG colour type %d / bit depth %d' % (ct, bd))
    if not 0 < w <= 16384 or not 0 < h <= 16384:
        raise ValueError('PNG size %dx%d out of range' % (w, h))
    bits = chans * bd
    stride, bpp = (w * bits + 7) // 8, max(1, bits // 8)
    raw = zlib.decompress(b''.join(idat))
    if len(raw) < h * (stride + 1):
        raise ValueError('PNG image data is truncated')
    out, prev = bytearray(h * stride), bytearray(stride)
    for y in range(h):
        base = y * (stride + 1)
        ft, cur = raw[base], bytearray(raw[base + 1:base + 1 + stride])
        if ft == 1:
            for i in range(bpp, stride):
                cur[i] = (cur[i] + cur[i - bpp]) & 255
        elif ft == 2:
            for i in range(stride):
                cur[i] = (cur[i] + prev[i]) & 255
        elif ft == 3:
            for i in range(stride):
                cur[i] = (cur[i] + (((cur[i - bpp] if i >= bpp else 0) + prev[i]) >> 1)) & 255
        elif ft == 4:
            for i in range(stride):
                a, b = (cur[i - bpp] if i >= bpp else 0), prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                cur[i] = (cur[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        elif ft != 0:
            raise ValueError('PNG row %d has filter type %d' % (y, ft))
        out[y * stride:(y + 1) * stride] = cur
        prev = cur
    n = w * h
    if bd == 16:
        s = bytes(out[0::2])                       # big-endian samples: keep the high byte
    elif bd < 8:
        per, mask, s = 8 // bd, (1 << bd) - 1, bytearray(n)
        for y in range(h):
            row = out[y * stride:(y + 1) * stride]
            for x in range(w):
                s[y * w + x] = (row[x // per] >> (8 - bd * (x % per + 1))) & mask
        if ct == 0:
            s = bytes(v * 255 // mask for v in s)
    else:
        s = bytes(out)
    rgba = bytearray(n * 4)
    if ct == 3:
        if not plte or len(plte) % 3:
            raise ValueError('palette PNG without a valid PLTE chunk')
        pal, alpha = plte, trns or b''
        lut = [(pal[i * 3:i * 3 + 3] + bytes([alpha[i] if i < len(alpha) else 255])) if i < len(pal) // 3
               else None for i in range(256)]
        try:
            rgba = b''.join(lut[i] for i in s)
        except TypeError:
            raise ValueError('palette index outside PLTE')
    elif ct in (0, 4):
        g = s if ct == 0 else s[0::2]
        rgba[0::4], rgba[1::4], rgba[2::4] = g, g, g
        rgba[3::4] = b'\xff' * n if ct == 0 else s[1::2]
    elif ct == 2:
        rgba[0::4], rgba[1::4], rgba[2::4], rgba[3::4] = s[0::3], s[1::3], s[2::3], b'\xff' * n
    else:
        rgba = s
    return w, h, bytes(rgba)


def png_write(path, w, h, rgb):
    def chunk(t, b):
        return struct.pack('>I', len(b)) + t + b + struct.pack('>I', binascii.crc32(t + b) & 0xffffffff)
    raw = b''.join(b'\0' + rgb[y * w * 3:(y + 1) * w * 3] for y in range(h))
    with open(path, 'wb') as f:
        f.write(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) +
                chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b''))


def logo_frame(png, width, height, bg='auto'):
    """PNG -> one full-screen LK frame (WIDTH x HEIGHT, 32-bit BGRA, opaque, rows top to bottom; the
    K1352 panel has MTK_LCM_PHYSICAL_ROTATION 0). A smaller PNG is centred on BG; PNG alpha is blended
    over BG. BG: '#RRGGBB', or 'auto' = the PNG's top-left pixel if it is opaque, else black.
    No scaling: a PNG larger than the screen is refused."""
    w, h, rgba = png_read(png)
    if w > width or h > height:
        raise ValueError('%s is %dx%d, larger than the %dx%d screen: resize it first (no scaling here)'
                         % (png, w, h, width, height))
    if bg == 'auto':
        bgc = tuple(rgba[0:3]) if rgba[3] == 255 else (0, 0, 0)
    else:
        m = re.fullmatch(r'#?([0-9a-fA-F]{6})', bg or '')
        if not m:
            raise ValueError('background %r is not #RRGGBB' % bg)
        bgc = tuple(bytes.fromhex(m.group(1)))
    r, g, b, a = bytearray(rgba[0::4]), bytearray(rgba[1::4]), bytearray(rgba[2::4]), rgba[3::4]
    blended = 0
    if a.count(255) != len(a):
        for i, al in enumerate(a):
            if al != 255:
                blended += 1
                r[i] = (r[i] * al + bgc[0] * (255 - al) + 127) // 255
                g[i] = (g[i] * al + bgc[1] * (255 - al) + 127) // 255
                b[i] = (b[i] * al + bgc[2] * (255 - al) + 127) // 255
    img = bytearray(w * h * 4)
    img[0::4], img[1::4], img[2::4], img[3::4] = b, g, r, b'\xff' * (w * h)
    frame = bytearray(bytes((bgc[2], bgc[1], bgc[0], 255)) * (width * height))
    x0, y0 = (width - w) // 2, (height - h) // 2
    for y in range(h):
        o = ((y0 + y) * width + x0) * 4
        frame[o:o + w * 4] = img[y * w * 4:(y + 1) * w * 4]
    return bytes(frame), {'png': png, 'png_sha256': sha256_file(png), 'png_size': '%dx%d' % (w, h),
                          'placed_at': [x0, y0], 'background': '#%02x%02x%02x' % bgc,
                          'alpha_blended_pixels': blended}


def cmd_logo(a):
    try:
        width, height = (int(x) for x in a.size.lower().split('x'))
    except ValueError:
        die('--size must be WxH, e.g. 720x1600')
    stock = open(a.stock_logo, 'rb').read()
    try:
        p = logo_parse(stock)
        raws = [logo_inflate(b) for b in p['blobs']]
    except (ValueError, zlib.error) as e:
        die('%s is not a usable MTK logo image: %s' % (a.stock_logo, e))
    if len(raws[0]) != width * height * 4:
        die('entry 0 of %s is %d bytes, not %dx%dx4 (wrong --size, or not a K1352 logo)'
            % (a.stock_logo, len(raws[0]), width, height))
    if not p['tail_zero'] or p['pad'].strip(b'\0'):
        die('%s has data outside the header, payload and signature blocks: refusing to repack it' % a.stock_logo)
    boot = [i for i, r in enumerate(raws) if r == raws[0]]
    res = {'stock_logo': a.stock_logo, 'stock_sha256': hashlib.sha256(stock).hexdigest(), 'entries': len(raws),
           'boot_logo_entries': boot, 'screen': '%dx%d' % (width, height),
           'signature_blocks_kept': len(p['trailer'])}
    if a.stock:
        img, frame, replaced = stock, None, []
        res['mode'] = 'stock'
    else:
        try:
            frame, info = logo_frame(a.png, width, height, a.bg)
            img = logo_build(stock, {i: frame for i in boot}, len(stock))
        except ValueError as e:
            die(str(e))
        replaced = boot
        res.update(mode='custom', **info)
    # self-check of the result, independent of how it was made
    q = logo_parse(img)
    if (len(q['blobs']) != len(p['blobs']) or q['trailer'] != p['trailer'] or not q['tail_zero']
            or q['header'][:4] + q['header'][8:] != p['header'][:4] + p['header'][8:] or len(img) != len(stock)):
        die('self-check: the new image does not keep the stock structure')
    for i, bl in enumerate(q['blobs']):
        if i in replaced:
            if logo_inflate(bl) != frame:
                die('self-check: entry %d does not decode to the new frame' % i)
        elif bl != p['blobs'][i]:
            die('self-check: entry %d changed' % i)
    tmp = a.out + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(img)
    os.replace(tmp, a.out)
    if a.preview:
        bgra = logo_inflate(q['blobs'][0])
        rgb = bytearray(width * height * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = bgra[2::4], bgra[1::4], bgra[0::4]
        png_write(a.preview, width, height, bytes(rgb))
        res['preview'] = a.preview
    res.update(out=a.out, sha256=hashlib.sha256(img).hexdigest(), bytes=len(img), replaced=replaced,
               payload_bytes=q['dsize'])
    print(json.dumps(res))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest='cmd', required=True)
    p = sp.add_parser('gpt'); p.add_argument('backup'); p.set_defaults(fn=cmd_gpt)
    p = sp.add_parser('sums'); p.add_argument('backup'); p.set_defaults(fn=cmd_sums)
    p = sp.add_parser('lp'); p.add_argument('super'); p.add_argument('--slot', type=int, default=0)
    p.add_argument('--all', action='store_true'); p.set_defaults(fn=cmd_lp)
    p = sp.add_parser('avbcheck'); p.add_argument('dir'); p.add_argument('--top', default='vbmeta')
    p.set_defaults(fn=cmd_avbcheck)
    p = sp.add_parser('vbmeta-flags'); p.add_argument('inp'); p.add_argument('out')
    p.add_argument('--flags', type=int, default=3); p.set_defaults(fn=cmd_vbmeta_flags)
    p = sp.add_parser('misc'); p.add_argument('inp'); p.add_argument('out')
    p.add_argument('--slot', choices=('a', 'b'), required=True); p.add_argument('--diff')
    p.add_argument('--unsuccessful', action='store_true',
                   help='leave successful_boot=0 on the chosen slot (bootloader then counts down 7 tries)')
    p.set_defaults(fn=cmd_misc)
    p = sp.add_parser('misc-decode'); p.add_argument('file'); p.set_defaults(fn=cmd_misc_decode)
    p = sp.add_parser('initboot'); p.add_argument('img'); p.set_defaults(fn=cmd_initboot)
    p = sp.add_parser('seccfg'); p.add_argument('file'); p.set_defaults(fn=cmd_seccfg)
    p = sp.add_parser('logo'); p.add_argument('stock_logo'); p.add_argument('out')
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument('--png', help='new boot logo (PNG, at most the screen size; smaller is centred)')
    g.add_argument('--stock', action='store_true', help="write the unit's own stock logo (back to stock)")
    p.add_argument('--bg', default='auto', help="background #RRGGBB around/under the PNG (default auto)")
    p.add_argument('--size', default='720x1600', help='screen size WxH (K1352: 720x1600)')
    p.add_argument('--preview', help='also write entry 0 of the result, decoded back, as this PNG')
    p.set_defaults(fn=cmd_logo)
    a = ap.parse_args()
    a.fn(a)


if __name__ == '__main__':
    main()
