#!/usr/bin/env python3
"""SD card layout for the Turbo EverDrive 2.x on the small PC Engines.

    tools/ted_card.py report <card>                      read only
    tools/ted_card.py make <card> <TEOS.PCE> [games-folder] [--saves folder] [--erase]
    tools/ted_card.py saves <card> [folder]              adds TEOS's missing save files
    tools/ted_card.py partition <whole card> [--erase]

<card> is a FAT32 partition (/dev/sdX1), a whole card (/dev/sdX, report
only) or an image file.

Why: the TED's own boot loader finds /TBED/OS.PCE with its accelerated SD
read, which slips on these consoles (PC Engine, Core Grafx II) where many bits fall
from one byte to the next (see README.md). A slip in a folder or in the
allocation table is "can't read FAT32 file system" or "can't find file /TBED/OS.PCE".
The loader reads the top folder until it meets TBED, and TBED until it
meets OS.PCE, so what lies BEFORE those entries is what matters. Long file
names are the worst: their entries are padded with FF FF and the next
entry begins with a low byte.

report walks that path (partition table, boot sector, the allocation
table's sectors for the chain, the top folder up to TBED, TBED up to
OS.PCE, OS.PCE itself) and counts the byte pairs with 5 or more falling
bits in each sector. It is this project's guess at the path: the TED's
loader is not open, so it may read more (the FSInfo sector is listed too).

make formats the partition as FAT32 and writes TBED first, TEOS first
in it as OS.PCE, then the games. The rest of each folder's first
sector is filled with deleted entries so the games' long names start in
the second sector, and the time stamps of the first entries and the boot
sector's unused code are cleared. (Anything written to the card later may
reuse those deleted entries: run report again after Windows has had it.)
It needs mkfs.fat and mtools. It erases the partition: --erase must be given, and for a block
device the script asks for the device's name again. The allocation table's
first sector is kept for TBED and OS.PCE alone: the games start
in its second sector (cluster 128), because cluster numbers like 3F 00 and
7F 00 followed by 40 00 and 80 00 are pairs the fast read slips on.

make also writes TEOS's save files into TBED (BRAM-01..08.BIN,
MB128-01..08.BIN, TENNOKOE.BIN), blank, or taken from --saves <folder>
(e.g. a copy of an old card's TBED) where a file there has the right size.
TEOS cannot create files: copying a save slot to or from the card writes
over the file already there, so without them every copy fails with "BRAM
save failed!". saves adds the missing ones to any card with a TBED
folder, keeping what is on it; report lists any that are missing.

partition writes a new partition table to a whole card (/dev/sdX): one
FAT32 partition from sector 2048, with none of the usual FE FF FF and no
odd start sector, which are such pairs too. Unplug and replug the card
afterwards, then run make on the new partition.
"""
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile


# TEOS's save files in /TBED, with the sizes TEOS insists on. TEOS never
# creates a file: copying a save slot to or from the card opens the file
# that is already there and writes over it in place (filefuncs.s,
# tos_slot_file / tos_m128_file; menu_init.s, tos_tbank_file). A missing
# file, or one of another size, is "BRAM save failed!", and the slot shows
# as empty. The blank contents are byte for byte those of the TEOS 3.01
# release: BRAM and TENNOKOE all FF, MB128 a formatted empty directory.
SAVES = ([("BRAM-%02d.BIN" % i, 2048) for i in range(1, 9)]
         + [("MB128-%02d.BIN" % i, 131072) for i in range(1, 9)]
         + [("TENNOKOE.BIN", 8192)])
MB128_HEAD = bytes.fromhex("32060200d2d3d8cddeb0bd313238")


def blank_save(name, size):
    if name.startswith("MB128"):
        return (MB128_HEAD + bytes(1024 - len(MB128_HEAD))).ljust(size, b"\xff")
    return b"\xff" * size


def name83(name):
    base, ext = name.split(".")
    return (base.ljust(8) + ext.ljust(3)).encode()


def falling(b):
    c = {}
    for x, y in zip(b, b[1:]):
        k = bin(x & ~y & 255).count("1")
        if k >= 5:
            c[k] = c.get(k, 0) + 1
    return c


class Fat32:
    def __init__(self, f):
        self.f = f
        self.base = 0
        b = self.sec(0)
        self.mbr = None
        if b[3:11] == b"EXFAT   ":
            sys.exit("this is exFAT, not FAT32: the TED cannot read it "
                     "(\"can't read FAT32 file system\"). Reformat as FAT32.")
        if b[3:11] == b"NTFS    ":
            sys.exit("this is NTFS, not FAT32: the TED cannot read it.")
        if not self.is_bpb(b):
            if b[510:512] != b"\x55\xAA" or b[0x1C2] == 0:
                sys.exit("no FAT32 boot sector and no partition table here")
            self.mbr = b
            self.base = struct.unpack_from("<I", b, 0x1C6)[0]
            b = self.sec(0)
            if b[3:11] == b"EXFAT   ":
                sys.exit("the first partition is exFAT, not FAT32: the TED cannot read it. "
                         "Reformat as FAT32.")
            if not self.is_bpb(b):
                sys.exit("the first partition is not FAT32")
        self.boot = b
        self.spc = b[13]
        self.rsv, self.nfat = struct.unpack_from("<HB", b, 14)
        if struct.unpack_from("<H", b, 22)[0]:
            sys.exit("this is FAT16 or FAT12: the TED wants FAT32")
        self.fatsz, = struct.unpack_from("<I", b, 36)
        self.root, = struct.unpack_from("<I", b, 44)
        self.fsinfo, = struct.unpack_from("<H", b, 48)
        self.data = self.rsv + self.nfat * self.fatsz

    @staticmethod
    def is_bpb(b):
        return b[0] in (0xEB, 0xE9) and b[11:13] == b"\x00\x02" and b[13] and b[16] in (1, 2)

    def sec(self, n):
        self.f.seek((self.base + n) * 512)
        return self.f.read(512)

    def put(self, n, b):
        assert len(b) == 512
        self.f.seek((self.base + n) * 512)
        self.f.write(b)

    def clus_sec(self, c):
        return self.data + (c - 2) * self.spc

    def next(self, c):
        s = self.rsv + c // 128
        return s, struct.unpack_from("<I", self.sec(s), c % 128 * 4)[0] & 0x0FFFFFFF

    def chain(self, c):
        """[(cluster, FAT sector that holds its entry)]"""
        out = []
        while 2 <= c < 0x0FFFFFF8 and len(out) < 100000:
            s, n = self.next(c)
            out.append((c, s))
            c = n
        return out

    def find(self, start, name, want_dir):
        """Scan a folder as a loader would: (sectors read, entries before the
        match, the entry's sector and offset, its first cluster, size)."""
        secs, before = [], []
        for c, _ in self.chain(start):
            for i in range(self.spc):
                n = self.clus_sec(c) + i
                b = self.sec(n)
                secs.append(n)
                for o in range(0, 512, 32):
                    e = b[o:o + 32]
                    if e[0] == 0:
                        return secs, before, None
                    if e[0] != 0xE5 and e[11] & 0x0F != 0x0F and e[:11] == name \
                            and bool(e[11] & 0x10) == want_dir:
                        cl = struct.unpack_from("<H", e, 26)[0] | struct.unpack_from("<H", e, 20)[0] << 16
                        return secs, before, (n, o, cl, struct.unpack_from("<I", e, 28)[0])
                    before.append("deleted" if e[0] == 0xE5 else
                                  "long-name part" if e[11] & 0x0F == 0x0F else
                                  e[:11].decode("latin-1"))
        return secs, before, None


def report(path):
    with open(path, "rb") as f:
        fs = Fat32(f)
        rows = []

        def add(what, n, b=None):
            b = fs.sec(n) if b is None else b
            rows.append((what, n, falling(b)))

        if fs.mbr is not None:
            rows.append(("partition table", -fs.base, falling(fs.mbr)))
        add("boot sector", 0)
        add("FSInfo (if the TED reads it)", fs.fsinfo)
        rsecs, rbefore, tbed = fs.find(fs.root, b"TBED       ", True)
        def fat_for(start, secs):             # the chain as far as it was followed
            return {x for _, x in fs.chain(start)[:-(-len(secs) // fs.spc)]}
        fat = fat_for(fs.root, rsecs)
        osf = tsecs = tbefore = None
        if tbed:
            tsecs, tbefore, osf = fs.find(tbed[2], b"OS      PCE", False)
            fat |= fat_for(tbed[2], tsecs)
        chain = fs.chain(osf[2]) if osf else []
        fat |= {s for _, s in chain}
        for s in sorted(fat):
            add("allocation table", s)
        for n in rsecs:
            add("top folder", n)
        for n in tsecs or []:
            add("TBED folder", n)
        ossecs = [fs.clus_sec(c) + i for c, _ in chain for i in range(fs.spc)][:(osf[3] + 511) // 512 if osf else 0]
        tot = {}
        for n in ossecs:
            for k, v in falling(fs.sec(n)).items():
                tot[k] = tot.get(k, 0) + v
        print("%-30s %10s  pairs with 5, 6, 7, 8 falling bits" % ("sector", "number"))
        bad = 0
        for what, n, c in rows:
            print("%-30s %10d  %s" % (what, n, " ".join("%3d" % c.get(k, 0) for k in (5, 6, 7, 8))))
            if "FSInfo" not in what:
                bad += sum(v for k, v in c.items() if k >= 6)
        print("%-30s %10s  %s" % ("OS.PCE, %d sectors" % len(ossecs), "",
                                  " ".join("%3d" % tot.get(k, 0) for k in (5, 6, 7, 8))))
        print()
        print("top folder: %d sector(s) read, %d entries before TBED%s" % (
            len(rsecs), len(rbefore), "" if tbed else "  -- TBED NOT FOUND"))
        for e in rbefore[:12]:
            print("    " + e)
        if tbed:
            print("TBED: %d sector(s) read, %d entries before OS.PCE%s" % (
                len(tsecs), len(tbefore), "" if osf else "  -- OS.PCE NOT FOUND"))
            for e in tbefore[:12]:
                print("    " + e)
        if osf:
            whole = all(b[0] == a[0] + 1 for a, b in zip(chain, chain[1:]))
            print("OS.PCE: %d bytes, %s" % (osf[3], "in one piece" if whole else "IN PIECES"))
        print()
        print("pairs with 6 or more falling bits on the way to OS.PCE: %d" % bad)
        if tbed:
            missing, wrong = check_saves(fs, tbed[2])
            if not missing and not wrong:
                print("TEOS save files in TBED: all %d there" % len(SAVES))
            for n in missing:
                print("TEOS save file MISSING: TBED/%s (copying that slot fails: run 'saves')" % n)
            for n, size, want in wrong:
                print("TEOS save file WRONG SIZE: TBED/%s is %d bytes, TEOS wants %d" % (n, size, want))
        return bad


def check_saves(fs, tbed):
    """([missing names], [(name, size, wanted size)]) for TEOS's save files."""
    missing, wrong = [], []
    for n, want in SAVES:
        hit = fs.find(tbed, name83(n), False)[2]
        if hit is None:
            missing.append(n)
        elif hit[3] != want:
            wrong.append((n, hit[3], want))
    return missing, wrong


def copy_saves(path, names, src):
    """Copy the named save files into TBED: from the folder src where it has
    the file at the right size (saves kept from an old card), blank if not."""
    tmp = tempfile.mkdtemp(prefix="ted_card.")
    try:
        for n, size in SAVES:
            if n not in names:
                continue
            data, frm = blank_save(n, size), "blank"
            if src and os.path.isfile(os.path.join(src, n)):
                if os.path.getsize(os.path.join(src, n)) == size:
                    data, frm = open(os.path.join(src, n), "rb").read(), "from " + src
                else:
                    frm = "blank (%s in %s is not %d bytes)" % (n, src, size)
            t = os.path.join(tmp, n)
            with open(t, "wb") as g:
                g.write(data)
            sh("mcopy", "-i", path, t, "::TBED/" + n)
            print("TBED/%s: %s" % (n, frm))
    finally:
        shutil.rmtree(tmp)


def sh(*a):
    env = dict(os.environ, MTOOLS_SKIP_CHECK="1")     # an odd partition start is not an error
    subprocess.run(a, check=True, stdout=subprocess.DEVNULL, env=env)


def confirm(path, whole):
    """Refuse anything but a removable card; ask for its name."""
    if not stat.S_ISBLK(os.stat(path).st_mode):
        return
    name = os.path.basename(path)
    disk = name.rstrip("0123456789").rstrip("p") if name[-1].isdigit() else name
    rem = "/sys/block/%s/removable" % disk
    if not os.path.exists(rem) or open(rem).read().strip() != "1":
        sys.exit("%s is not a removable disk: not touching it" % path)
    if whole and name != disk:
        sys.exit("give the whole card (/dev/%s), not a partition" % disk)
    if not whole and name == disk:
        sys.exit("give the partition (%s1), not the whole card" % path)
    if input("everything on %s will be erased. Type its name (%s) to go on: " % (path, name)) != name:
        sys.exit("not erased")


def partition(path, erase):
    if not erase:
        sys.exit("partition erases %s: give --erase" % path)
    confirm(path, True)
    with open(path, "r+b") as f:
        total = f.seek(0, 2) // 512
        assert total > 2048 + 65536, "too small"
        size = min(total - 2048, 0xFFFFFFFF)
        m = bytearray(512)
        m[0x1B8:0x1BC] = b"\x01\x02\x04\x08"   # a disk signature, so Windows writes none
        m[0x1BE:0x1CE] = (b"\x00\x00\x01\x00"  # not bootable; first CHS: unused with type 0C
                          b"\x0C\x00\x01\x00"  # FAT32, LBA; last CHS: unused
                          + struct.pack("<II", 2048, size))
        m[510:512] = b"\x55\xAA"
        f.seek(0)
        f.write(bytes(m))
        f.seek(2048 * 512)                    # so the old file system is not found there
        f.write(bytes(512))
        os.fsync(f.fileno())
    print("partition table written: FAT32 from sector 2048, %d sectors." % size)
    print("pairs with 5, 6, 7, 8 falling bits in it: %s"
          % " ".join("%d" % falling(bytes(m)).get(k, 0) for k in (5, 6, 7, 8)))
    print("Unplug the card, plug it in again, then: ted_card.py make <its partition> ...")


def add_saves(path, src):
    """Add TEOS's missing save files to a card that make (or anyone) laid
    out, without erasing it. Existing files are never touched."""
    with open(path, "rb") as f:
        fs = Fat32(f)
        _, _, tbed = fs.find(fs.root, b"TBED       ", True)
        if not tbed:
            sys.exit("no TBED folder on %s" % path)
        missing, wrong = check_saves(fs, tbed[2])
        first = fs.clus_sec(tbed[2])
        free = [o for o in range(0, 512, 32) if fs.sec(first)[o] in (0x00, 0xE5)]
        clus = fs.spc * 512
        low = sum(1 for c in range(2, 128) if fs.next(c)[1] == 0)
    for n, size, want in wrong:
        print("TBED/%s is %d bytes, TEOS wants %d: left alone. Copying that slot will "
              "fail until it is replaced (save what is in it first)." % (n, size, want))
    if not missing:
        print("no save file missing in TBED")
        return
    if stat.S_ISBLK(os.stat(path).st_mode):
        if input("save files will be added to TBED on %s. Type its name (%s) to go on: "
                 % (path, os.path.basename(path))) != os.path.basename(path):
            sys.exit("nothing written")
    tmp = tempfile.mkdtemp(prefix="ted_card.")
    try:
        # As make does: fillers in the free entries of TBED's first sector, so
        # the new entries go in a later one, and a filler file over the free
        # clusters below 128, so the new files' cluster numbers stay out of the
        # allocation table's first sector.
        empty = os.path.join(tmp, "empty")
        open(empty, "wb").close()
        for i in range(len(free)):
            sh("mcopy", "-i", path, empty, "::TBED/PAD%05d.TMP" % i)
        if low:
            big = os.path.join(tmp, "fill")
            with open(big, "wb") as g:
                g.truncate(low * clus)
            sh("mcopy", "-i", path, big, "::TBED/FILLER.TMP")
        copy_saves(path, missing, src)
        if low:
            sh("mdel", "-i", path, "::TBED/FILLER.TMP")
    finally:
        shutil.rmtree(tmp)
    with open(path, "r+b") as f:              # the fillers become deleted entries again
        fs = Fat32(f)
        s = bytearray(fs.sec(first))
        for o in range(0, 512, 32):
            if s[o:o + 3] == b"PAD" and s[o + 8:o + 11] == b"TMP":
                assert s[o + 26:o + 28] == b"\0\0" and s[o + 20:o + 22] == b"\0\0", "filler has data"
                s[o:o + 32] = b"\xE5" + b" " * 10 + bytes(21)
        fs.put(first, bytes(s))
        os.fsync(f.fileno())
    print()
    report(path)


def make(path, osf, games, erase, saves=None):
    if not erase:
        sys.exit("make erases %s: give --erase" % path)
    assert os.path.getsize(osf) == 32768, "%s is not 32768 bytes" % osf
    confirm(path, False)
    sh("mkfs.fat", "-F", "32", path)
    sh("mmd", "-i", path, "::TBED")
    sh("mcopy", "-i", path, osf, "::TBED/OS.PCE")
    empty = path + ".empty" if not stat.S_ISBLK(os.stat(path).st_mode) else "/tmp/ted_card.empty"
    open(empty, "wb").close()
    for i in range(15):                       # fill the first sector of both folders,
        sh("mcopy", "-i", path, empty, "::PAD%05d.TMP" % i)
    for i in range(13):                       # so that no long name shares it
        sh("mcopy", "-i", path, empty, "::TBED/PAD%05d.TMP" % i)
    os.remove(empty)
    with open(path, "rb") as f:               # keep the games out of the allocation
        fs = Fat32(f)                         # table's first sector: clusters up to 127
        used = max(c for c in range(2, 128) if fs.next(c)[1])
        fill = (127 - used) * fs.spc * 512
    if fill:
        big = "/tmp/ted_card.fill" if stat.S_ISBLK(os.stat(path).st_mode) else path + ".fill"
        with open(big, "wb") as g:
            g.truncate(fill)
        sh("mcopy", "-i", path, big, "::FILLER.TMP")
        os.remove(big)
    # TEOS's save files: after the filler, so their clusters stay out of the
    # allocation table's first sector, and while TBED's fillers still hold
    # its first sector, so their entries go in the second.
    copy_saves(path, [n for n, _ in SAVES], saves)
    if games:
        for e in sorted(os.listdir(games)):
            sh("mcopy", "-s", "-i", path, os.path.join(games, e), "::")
    if fill:
        sh("mdel", "-i", path, "::FILLER.TMP")
    with open(path, "r+b") as f:
        fs = Fat32(f)
        assert fs.mbr is None
        b = bytearray(fs.boot)
        b[90:510] = bytes(420)                # the boot code and its message: unused
        b[24:26] = b"\x20\x00"                # sectors per track: 32 (63 is 3F 00)
        b[26:28] = b"\x10\x00"                # heads: 16 (likewise)
        b[71:82] = b"PCE        "             # the label field (was NO NAME)
        fs.put(0, bytes(b))
        _, before, tbed = fs.find(fs.root, b"TBED       ", True)
        assert tbed and not before, "TBED is not the first entry"
        _, before, o = fs.find(tbed[2], b"OS      PCE", False)
        assert o and before == [".          ", "..         "], "OS.PCE is not first in TBED"

        def clean(n, offs):                   # time stamps: 1980-01-01 00:00
            s = bytearray(fs.sec(n))
            for at in offs:
                s[at + 13:at + 20] = b"\0\0\0\x21\0\x21\0"
                s[at + 22:at + 26] = b"\0\0\x21\0"
            fs.put(n, bytes(s))
        clean(tbed[0], [tbed[1]])
        clean(fs.clus_sec(tbed[2]), [0, 32, 64])

        def unpad(n, first):                  # the fillers become deleted entries
            s = bytearray(fs.sec(n))
            for at in range(first, 512, 32):
                assert s[at:at + 3] == b"PAD" and s[at + 8:at + 11] == b"TMP", "filler not where expected"
                s[at:at + 32] = b"\xE5" + b" " * 10 + bytes(21)
            fs.put(n, bytes(s))
        unpad(tbed[0], 32)
        unpad(fs.clus_sec(tbed[2]), 96)
        os.fsync(f.fileno())
    print("written. The path the TED's loader takes on it:")
    print()
    return report(path)


def main():
    a = [x for x in sys.argv[1:] if x != "--erase"]
    saves = None
    if "--saves" in a:
        i = a.index("--saves")
        if i + 1 >= len(a) or not os.path.isdir(a[i + 1]):
            sys.exit("--saves wants a folder")
        saves = a[i + 1]
        del a[i:i + 2]
    if len(a) == 2 and a[0] == "report":
        report(a[1])
    elif len(a) == 2 and a[0] == "partition":
        partition(a[1], "--erase" in sys.argv)
    elif len(a) in (3, 4) and a[0] == "make":
        make(a[1], a[2], a[3] if len(a) == 4 else None, "--erase" in sys.argv, saves)
    elif len(a) in (2, 3) and a[0] == "saves":
        add_saves(a[1], a[2] if len(a) == 3 else saves)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
