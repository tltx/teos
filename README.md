*****************************************************************************

TEOS with a slow SD read, for the small PC Engines
==================================================

  **A fork of John Brandwood's TEOS 3.01 for the Turbo EverDrive v2, with
  two instructions added so that it reads the SD card reliably on a
  console where the stock read silently corrupts data, and a script that
  lays out an SD card the cart's own boot loader can read on such a
  console.**

  Everything below the second line of stars is the original TEOS README.
  TEOS is Copyright John Brandwood 2019-2022, under the Boost Software
  License 1.0 (LICENSE_1_0.TXT). The changes here are under the same
  license.


Why this exists
---------------

On my first-generation PC Engine (the white one) with a Turbo EverDrive
2.5, games loaded from the SD card were damaged now and then: crashes,
wrong graphics, a game that worked one load and not the next. The cart
also often failed to start at all, with `SD IO error`,
`can't read FAT32 file system` or `can't find file /TBED/OS.PCE`. The same
cart with the same card in a PC Engine Duo never failed. My Core Grafx II
showed the same faults, and this fork fixes them there too (by use, not
counted with the test ROM).

I wrote a test ROM that reads known sectors from the card in several ways
and counts the errors. What it found:

* The fault is in TEOS's fast sector read (`spi_rd_fast` in `sd.s`): a
  `TAI` block transfer from the cart's SPI register with the cart's
  "accelerated read" on, at the CPU's full speed. Now and then one byte
  arrives twice and the rest of that 512-byte sector arrives one byte
  late. Nothing reports it.
* On the first-generation console 5 to 13 % of sectors slipped, depending
  on the session. On the Duo: 0.
* It happens almost only where a byte `FF` is followed by a byte with 7 or
  8 bits low (`FF 00` is the worst). Random data hardly ever slips; data
  like `FF 00 FF 01` slips in nearly every sector. That points to an
  electrical cause (many data lines switching low at once disturbing the
  cart's count of reads), not a timing budget that is simply too tight.
* Extra load on the console's expansion port made it about three times
  worse.
* The same `TAI` read with the CPU at **low speed** (`CSL`) gave 0 errors
  in every run (ten runs). So did the plain read (send `FF`, wait for the
  busy flag, read).

Two consoles with it, the white PC Engine and the Core Grafx II, make a
single marginal console unlikely; the cart, or the TED 2.5 with this
console family, is the better suspect. The original PC Engine, the Core
Grafx and the Core Grafx II are the same design, so I expect the Core
Grafx (not tried) to behave the same. The Duo, a different design, does
not. I have one cart, so whether every TED 2.5 does this I cannot say.

A longer write-up is in [WHY.md](WHY.md).


What is changed
---------------

* **`sd.s`**: `csl` at the start of `spi_rd_fast` and `csh` at its end, so
  every sector is read with the CPU at low speed. A 1 MiB game takes about
  3 seconds longer to load (512 bytes x 6 cycles at 1.79 MHz is 1.7 ms a
  sector against 0.43 ms).
* **`menu_info.s`**: the info screen says "TEOS + slow SD read patch", so
  you can tell which TEOS is running.
* **`build.sh`**: build on Linux or macOS.
* **`tools/ted_card.py`**: lays out an SD card for the cart (below).

Result on the console that had the problem: five loads of a 1 MiB test
image in a row with no error, where stock TEOS damaged most loads. That was
with the extra load on the expansion port still attached, the harder case.
Games and the 240p test suite run.

Built with HuC at commit 0230c17, this source gives `TEOS.PCE` md5
`fab456fe7ce533ab8730c5bda5b2bad2` (32 768 bytes). It is on top of the
latest upstream commit, one after v3.01 ("Protect against tos_print_msg()
control codes within filename strings"). The binary tested on the console
was the same patch on v3.01 itself, md5 `cc4ceaf073fb35e34d244dd39745a3fa`;
the two differ only by that upstream fix. (Unpatched v3.01 built the same
way gives the official release, `1a3504714c41001e609ea2f831171bfa`, which
is how the build was checked.)


What it cannot fix: the cart's own boot loader
----------------------------------------------

Before TEOS runs, the cart's own boot loader (in the cart, not open
source) reads the file system and `/TBED/OS.PCE` with the same fast read.
A slip there gives the start-up errors above, or a TEOS that is damaged
and does not start. Power off and on and it usually comes up the next
time. On my console, with stock or patched TEOS as `OS.PCE`, 3 or 4 cold
starts in 10 failed.

The patched TEOS cannot help with that, because it is the thing being
read. What can help is what the loader has to read:
`tools/ted_card.py`.


Making an SD card: tools/ted_card.py
------------------------------------

The loader reads the partition table, the boot sector, the top folder
until it meets `TBED`, `TBED` until it meets `OS.PCE`, the allocation
table for those, and `OS.PCE`. Windows fills exactly those places with
byte pairs the fast read slips on: long file names (padded with `FF FF`),
`System Volume Information`, the volume label, the partition starting at
an odd sector, cluster numbers like `3F 00` before `40 00`.

`ted_card.py` makes a FAT32 card where none of those sectors has such a
pair:

* `TBED` is the first entry in the top folder and `OS.PCE` the first file
  in `TBED`, and both folders' first sectors hold nothing else, so no long
  name shares them.
* The boot sector's unused code and message are cleared, the time stamps
  of those first entries are zeroed, and heads and sectors per track are
  written as 16 and 32 rather than 255 and 63.
* The games start at cluster 128, outside the allocation table's first
  sector.
* `partition` writes a partition table with one FAT32 partition starting
  at sector 2048.
* It also writes TEOS's save files into `TBED` (`BRAM-01..08.BIN`,
  `MB128-01..08.BIN`, `TENNOKOE.BIN`). **TEOS cannot create files.**
  Copying a save slot to or from the card writes over the file that is
  already there, and without them every copy fails with
  `BRAM save failed!`.

Needs Python 3, `mkfs.fat` (dosfstools) and mtools. Linux:

```
lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT,RM     # find the card: RM = 1
sudo umount /dev/sdX1

# Optional, whole card: a new partition table (erases the card).
sudo python3 tools/ted_card.py partition /dev/sdX --erase
#   unplug the card and plug it in again

# Format and fill the partition (erases it):
sudo python3 tools/ted_card.py make /dev/sdX1 TEOS.PCE ~/pce-games --erase

# Check any card, read only:
sudo python3 tools/ted_card.py report /dev/sdX1

# Add TEOS's save files to a card that lacks them (nothing is erased):
sudo python3 tools/ted_card.py saves /dev/sdX1
```

To keep your saves, copy the old card's `TBED` folder somewhere first and
give it to `make` with `--saves <folder>`. Any save file there with the
right size is used in place of a blank one.

For a block device, `make`, `partition` and `saves` ask you to type the
device's name before they write, and they refuse a disk that is not
removable. They also work on image files.

After you have written to the card from Windows or macOS, run `report`
again: they may reuse the cleared entries and add files in the wrong
places. `report` prints how many sectors on the loader's path have byte
pairs with 6 or more bits falling (0 is the goal) and lists any missing
save files.

**Measured:** on the console above, with a card laid out this way (and a
small first-stage loader in place of TEOS as `OS.PCE`, not included
here), the cart's start-up failures went from 7 in 20 to 0 in 20. Both
changed at once, so how much the layout alone does is not measured. Note
that TEOS itself, as `OS.PCE`, still contains such pairs (`report` counts
them in its last row), so expect an occasional failed start. Power off and
on.


Is this for you?
----------------

If you use a Turbo EverDrive v2 in one of the small PC Engines (the
original white PC Engine, Core Grafx or Core Grafx II) and see damaged
games, games that work one load and not the next, or start-up errors.
Tested on the white PC Engine and the Core Grafx II; the Core Grafx is the
same design. If your setup has no problem, stock TEOS loads faster.


*****************************************************************************

*****************************************************************************

TEOS
====

  **A replacement Operating System for Krikzz's Turbo Everdrive v2**

  Copyright John Brandwood 2019-2022.

  Distributed under the Boost Software License, Version 1.0.

  (See the accompanying file LICENSE_1_0.txt or the copy at
        http://www.boost.org/LICENSE_1_0.txt)


*****************************************************************************

About
-----

This is a replacement Operating System for Krikzz's Turbo Everdrive v2.

Please do NOT try to use this on an old Turbo Everdrive v1, IT WILL NOT WORK!


While TEOS is graphically nicer than the original Turbo Everdrive OS, the real reasons for using it are ...

* It allows the TurboGrafx (and PC Engine) to use the Turbo Everdrive v2 as a Super System Card, avoiding the need to buy the very-expensive US TurboGrafx Super System Card.
* It avoids the potentially damaging memory bus-fighting that occurs with Krikzz's OS when running the PC Engine (or TurboGrafx) Super System Card HuCARD on the Turbo Everdrive.
* It supports copying the PC Engine's "Backup RAM" contents to and from the Turbo Everdrive's SD card.
* It supports copying the PC Engine's "Memory Base 128" contents to and from the Turbo Everdrive's SD card.
* It fixes the graphics corruption in the Japanese "POPULOUS" HuCARD game.
* It supports the use of the Japanese "Tennokoe Bank" HuCARD utility.


*****************************************************************************

TEOS Release v3.01 (2022/06/12)
-------------------------------

Just extract the contents of the release "TEOS-3.01-2022-06-12.ZIP" file, and then copy the extracted files to the root of your Turbo EverDrive's SD card.

In particular ... the contents of the /TBED/ directory *must* go in that directory.

If you have already got some files with the same name in your /TBED/ directory, then please do NOT overwrite those files, or you will lose your existing BRAM saves!


Note that TEOS works both as a HuCARD image, and as a replacement for Krikzz's original Turbo Everdrive OS.

* To run it as a HuCARD, just select and run TEOS.PCE from your existing Turbo Everdrive OS.
* To replace Krikzz's original Turbo Everdrive OS with TEOS, just rename TEOS.PCE to OS.PCE and copy the OS.PCE file to the /TBED/ folder on your SD card.


For Turbo GT (and Turbo Express) owners there is also a version of TEOS called TEOS-GT.PCE which avoids using the high-resolution text mode, and so is a bit more readable on their LCD screen.


If you find any problems, then it would be better to report them in the "Homebrew Development" section of the "PC Engine Software Bible forum" (https://pcengine.proboards.com/board/5/homebrew-development), rather than cluttering up KRIKzz's official Turbo Everdrive forum.


*****************************************************************************

Changes since TEOS Beta 5 (2021/01/26)
--------------------------------------

* Support uploading HuCARD games to the TED2 through USB with either Krikzz's "turbo-usb2.exe", or Dave Shadoff's PCE_TurboEverdrive_USB (https://github.com/dshadoff/PCE_TurboEverdrive_USB).
* Backup and restore NEC's Memory Base 128 (a.k.a. Koei's Save Kun) images to and from the TED2's SD card.
* Enable the TED2's "Street Fighter 2" memory mapper for all HuCARDs larger than 1MByte, to allow for future homebrew games using the mapper.
* Fix missing color in "Order of the Gryffon" password screen.


*****************************************************************************

Changes for TEOS Beta 5 (2021/01/26)
------------------------------------

TEOS Beta 5 fixes initialization problems with the following games ...

* Tower of Druaga
* Space Harrier
* Shiryou Sensen
* Out Live
* Benkei Gaiden
* Gekisha Boy
* Night Creatures


*****************************************************************************

Building a new TEOS from Source Code
------------------------------------

The source code for TEOS can be found on GITHUB at https://github.com/jbrandwood/teos

You will need to use a recent version of the PCEAS assembler to successfully build TEOS.


The PCEAS assembler is one component of the HuC project which can be found on GITHUB at https://github.com/jbrandwood/huc


*****************************************************************************
