# Why: Turbo EverDrive 2.5 on a first-generation PC Engine, the SD read slip

Written November 2026. One console (first-generation PC Engine, white), one
Turbo EverDrive 2.5 (boot loader v1.01), one PC Engine Duo for
comparison. Everything marked **measured** was counted on that hardware;
everything marked **inferred** or **not known** is my reading.

## What goes wrong

When the cart reads the SD card with its **accelerated read**, a byte now
and then arrives twice and the rest of that 512-byte sector arrives one
byte late. Nothing reports it. Depending on which sector it hits:

| Sector hit | What the user sees |
|---|---|
| A game being loaded | The game is damaged: crashes, wrong graphics |
| `OS.PCE` (KRIKzz's OS or TEOS) being loaded by the boot loader | The OS does not start, or starts and misbehaves |
| A folder or the allocation table | `can't read FAT32 file system`, `can't find file /TBED/OS.PCE`, files missing from the list |
| Any sector, followed by the next SD command | `SD IO error` (`ERROR:D3`), probably: see "Not known" |

The accelerated read is the mode where each CPU read of the SPI data
register returns the byte already received and starts the shift for the
next one, with no busy check. TEOS uses it under a `TAI` block transfer;
the cart's own boot loader behaves as if it does the same.

## Measured

A test ROM (not published here) reads known sectors from the card five
ways and counts the faults.

| Condition | Result |
|---|---|
| Duo, same cart, same card | 0 faults in every mode |
| First-gen console, accelerated read under `TAI`, CPU at full speed | 5 to 8 % of sectors slip (three runs); 13 % in another session |
| The same with the accelerated read in an `LDA`/`STA` loop (4 times slower) | 0 |
| The same under `TAI` with the CPU at low speed (`CSL`) | 0, in every run (ten runs) |
| Plain read (send `FF`, wait for the busy flag, read) | 0, in every run |
| Which data slips | Almost only where an `FF` is followed by a byte with 7 or 8 bits low. `FF 00 FF 01` data: nearly every sector. Random data: 0 |
| Kind of fault | Always "a byte twice, the rest one late". Never a byte missing, never a wrong bit |
| Destination | The same whether the bytes go to the console's RAM or the cart's |
| With a light extra load on the expansion port (33 R, then a buffer input, on each bus line) | About 3 times the slips; the slower loop now slips too (about 4 % of sectors); data with fewer falling bits slips too. Low CPU speed and the plain read stay at 0 |
| TEOS 3.01 with `CSL` added around its sector read | Load test: 5 loads of 1 MiB, 0 errors (before: errors in most loads) |
| Starts with TEOS as `OS.PCE`, extra load fitted | 7 of 20 fail |
| Starts with a small first-stage `OS.PCE` and a card layout that avoid such byte pairs, extra load fitted, 1.9 GB card | 0 of 20 fail for this reason |

## What I think it is (inferred)

**The cart misses one read of the SPI data register.** The CPU reads the
register twice, the cart starts only one shift, so the CPU gets the same
byte twice and everything after is one late. A late or corrupted data byte
would give a wrong byte in place, not a shifted stream, and a spurious
extra read would lose a byte; neither is ever seen.

**It is electrical, not a timing budget that is simply too tight.** A
fixed timing shortfall would not care what the data is. This cares a great
deal: it needs the cart's eight data outputs to go from all high to nearly
all low. Under `TAI` the bus sits at `FF` from the cart's read through the
CPU's write of the same byte, and the next read then pulls seven or eight
lines low at once. That is the signature of simultaneous-switching noise:
the cart's ground or supply bounces when its data drivers switch together,
and the cart's view of a strobe or an address line is disturbed for a
moment, at the moment it decides whether a new read has begun.

**The first-generation console gives it less margin than the Duo.** Same
cart, same card, zero faults on the Duo. More load on the bus makes it
worse, low CPU speed (longer cycles, more time to settle) cures it.

Not known: which signal is disturbed, whether it is on the cart or on the
console's side of the slot, and how the first-generation console differs
electrically from the Duo at the slot. None of this was scoped.

## Is it this cart, this console, or every such pair? (not known)

* **The cart is not broken.** It is faultless on the Duo, and on the
  first-generation console it runs games and the 240p suite once they are
  loaded correctly.
* **A damaged bus driver on the cart is unlikely.** A weak or dead output
  gives wrong bits, on particular lines. There are no wrong bits at all;
  the data that arrives is right, only counted wrong.
* **Not one marginal console.** A Core Grafx II, the same design as the
  white PC Engine, shows the same faults with this cart, and the slow
  read fixes them there too (seen in use; no counts taken). That leaves
  the cart, or the TED 2.5 with this console family. The Core Grafx, the
  same design again, was not tried.
* **If every Turbo EverDrive 2.5 did this on every first-generation
  console at these rates it would be widely known**, since at 5 % of
  sectors most large loads would be damaged. I have not found it described,
  which suggests a marginal cart rather than every TED 2.5. That is an
  argument from silence, not a measurement, and with one cart it cannot
  be settled.

## What KRIKzz could do

In order of cost. The first two are firmware only and would remove the
symptom on this console.

1. **Check the CRC the card already sends.** Every SD data block ends
   with a CRC16 that the loader reads and discards. Checking it and reading
   the sector again on a mismatch turns silent damage into a retry. This
   catches any read fault, whatever its cause.
2. **Retry instead of stopping.** On `ERROR:D2`/`D3`, initialise the card
   again and try a few times before showing `SD IO error`.
3. **Read at the CPU's low speed.** `CSL` before the sector transfer and
   `CSH` after, in the boot loader and the OS. Two instructions; measured
   here at 0 faults, and a 1 MiB load takes about 3 seconds longer. Or use
   the busy-checked read for the boot loader's few sectors.
4. **Make the read count robust in the FPGA.** Take the "new read" decision
   from a strobe that has been sampled stable for two or more clock
   periods, so that a disturbance of a few nanoseconds cannot hide a read.
5. **Soften the data outputs.** If the FPGA drives the data bus directly,
   use the slow slew setting and a lower drive strength on those eight
   pins. Eight outputs falling together is what sets it off; slower edges
   make less bounce. If a separate buffer drives the bus, this needs series
   resistors, which is a board change.
6. **On a new board revision:** series resistors on the data lines and
   more supply decoupling next to whatever drives them.

TEOS could do 1 and 3 on its own for everything it reads; 3 is what
this fork does. It cannot help the boot
loader, which reads `OS.PCE` before any OS runs.

## What a user can do today

* Use TEOS with the low-speed read patch (this fork).
* Lay the card out so the boot loader meets as few such byte pairs as
  possible: `tools/ted_card.py` (FAT32, `TBED` first, `OS.PCE` first in
  it, no long names in the first sectors). It also writes TEOS's save
  files (`BRAM-01.BIN` ... `TENNOKOE.BIN`) into `TBED`: TEOS cannot create
  them, and without them every save-slot copy fails. For a card laid
  out some other way: `tools/ted_card.py saves <partition>`.
