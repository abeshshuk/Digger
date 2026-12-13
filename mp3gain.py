"""Lossless MP3 volume change, the way MP3Gain does it: every MP3 frame stores a 'global gain' value per
granule and channel; adding 1 to it raises the decoded level by exactly 1.5 dB. Nothing is decoded or
re-encoded, so there's no quality loss, and the change can be undone by applying the opposite steps."""
import os

BITRATES = {  # (version_is_mpeg1, layer3) kbps tables
    True: [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0],
    False: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0],
}
RATES = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}   # by version bits


def _crc16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x8005) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def _get(buf, bitpos, n):
    v = 0
    for i in range(n):
        byte = buf[(bitpos + i) >> 3]
        v = (v << 1) | ((byte >> (7 - ((bitpos + i) & 7))) & 1)
    return v


def _set(buf, bitpos, n, v):
    for i in range(n):
        bit = (v >> (n - 1 - i)) & 1
        idx, sh = (bitpos + i) >> 3, 7 - ((bitpos + i) & 7)
        buf[idx] = (buf[idx] & ~(1 << sh)) | (bit << sh)


def _frames(buf):
    """Yield (offset, length, mpeg1, mono, crc) for each MPEG audio layer III frame."""
    i = 0
    if buf[:3] == b"ID3" and len(buf) > 10:                       # skip an ID3v2 tag
        size = (buf[6] & 0x7F) << 21 | (buf[7] & 0x7F) << 14 | (buf[8] & 0x7F) << 7 | (buf[9] & 0x7F)
        i = 10 + size + (10 if buf[5] & 0x10 else 0)
    n = len(buf)
    while i + 4 <= n:
        if buf[i] != 0xFF or (buf[i + 1] & 0xE0) != 0xE0:
            if buf[i:i + 3] == b"TAG" or buf[i:i + 8] == b"APETAGEX":
                return
            i += 1
            continue
        ver = (buf[i + 1] >> 3) & 3            # 3 = MPEG1, 2 = MPEG2, 0 = MPEG2.5
        layer = (buf[i + 1] >> 1) & 3          # 1 = layer III
        crc = not (buf[i + 1] & 1)
        bri = buf[i + 2] >> 4
        sri = (buf[i + 2] >> 2) & 3
        pad = (buf[i + 2] >> 1) & 1
        mono = (buf[i + 3] >> 6) == 3
        if ver == 1 or layer != 1 or bri in (0, 15) or sri == 3:
            i += 1
            continue
        mpeg1 = ver == 3
        br = BITRATES[mpeg1][bri] * 1000
        sr = RATES[ver][sri]
        length = (144 * br // sr if mpeg1 else 72 * br // sr) + pad
        if length < 21 or i + length > n:
            return
        yield i, length, mpeg1, mono, crc
        i += length


def _gain_slots(mpeg1, mono):
    """Bit offsets of every global_gain field, counted from the start of the side info."""
    nch = 1 if mono else 2
    if mpeg1:
        start, block, ngr = 9 + (5 if mono else 3) + 4 * nch, 59, 2
    else:
        start, block, ngr = 8 + (1 if mono else 2), 63, 1
    return [start + (gr * nch + ch) * block + 21 for gr in range(ngr) for ch in range(nch)]


def headroom(path):
    """(min, max) global_gain values in the file, to know how far it can be moved."""
    buf = open(path, "rb").read()
    lo, hi, n = 255, 0, 0
    for off, _, mpeg1, mono, crc in _frames(buf):
        si = (off + 4 + (2 if crc else 0)) * 8
        for slot in _gain_slots(mpeg1, mono):
            g = _get(buf, si + slot, 8)
            lo, hi, n = min(lo, g), max(hi, g), n + 1
    return (lo, hi, n)


def apply(path, steps):
    """Change the volume by steps x 1.5 dB. Returns the number of frames changed."""
    if not steps:
        return 0
    buf = bytearray(open(path, "rb").read())
    if any(crc for _, _, _, _, crc in _frames(buf)):
        return 0                                    # rare CRC-protected files: leave them be
    count = 0
    for off, _, mpeg1, mono, crc in _frames(buf):
        si_bytes = (17 if mono else 32) if mpeg1 else (9 if mono else 17)
        si = (off + 4 + (2 if crc else 0)) * 8
        for slot in _gain_slots(mpeg1, mono):
            g = _get(buf, si + slot, 8)
            if g:                                   # 0 means silence in this granule: leave it
                _set(buf, si + slot, 8, max(1, min(255, g + steps)))
        if crc:                                     # the CRC covers the side info, so redo it
            c = _crc16(bytes(buf[off + 2:off + 4]) + bytes(buf[off + 6:off + 6 + si_bytes]))
            buf[off + 4], buf[off + 5] = c >> 8, c & 0xFF
        count += 1
    tmp = path + ".gain.tmp"
    with open(tmp, "wb") as f:
        f.write(buf)
    os.replace(tmp, path)
    return count
