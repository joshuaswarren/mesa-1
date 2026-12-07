# AGX2 disassembler round-trip receipt (2026-11-29, lane w82)

Row R76: `agx_disasm` round-trip — disassemble–reassemble the shipped
shader set, verify byte-identical for supported encodings.

## Scope

- **Shipped set**: `src/asahi/isa/test/cases.txt` — 555 encoded
  instructions (79 distinct mnemonics) shipped with the AGX2
  disassembler. Every case disassembles to a named instruction; no
  `<unknown instr>` fallbacks.
- **Disassemble**: `test/disasm.py` against `AGX2.xml` (the generated C
  disassembler `agx2_disassemble` is emitted from the same spec, so
  spec-level coverage is shared).
- **Reassemble**: new `test/asm.py`, committed alongside. It parses the
  disassembled text back into per-field candidate values using the
  encoding cases in `AGX2.xml`, verifies every candidate by running it
  back through the real decoder, and deposits bits in spec order
  (`insert_bits`, the true inverse of `Bits.extract` — `deposit_bits`
  is numeric-order and is not an inverse for multi-range fields such
  as `40:48 70:71 8`).
- **Harness**: `test-roundtrip.py` — for each case: disasm → text →
  enumerate all instruction words that re-decode to the same text →
  compare against the original bytes.

Run:

```
cd src/asahi/isa && python3 test-roundtrip.py test/cases.txt
```

## Result

```
555 cases: 445 identical, 110 ambiguous, 0 mismatch, 0 unassembled,
0 disasm errors
```

- **445 / 555 byte-identical round-trips**: the printed text uniquely
  determines the original encoding.
- **110 / 555 ambiguous**: the original word is inside the reassembly
  candidate set, but the printed form admits more than one encoding.
  Every ambiguous bit is invisible to the decoder (it does not appear
  in the text by construction — each candidate is verified through the
  real decoder), i.e. these are reserved / don't-care bits inside
  operand fields that the ISA's printed form provably cannot recover.
  Example groups:

  | cases | free bits | example |
  |------:|-----------|---------|
  | 29 | 25, 53–55 | `load r0, du64, 0, i32, x, a` |
  | 21 | 22 | `smpf ... auto_lod, gather_*, a` |
  | 18 | 25, 54–55 | `load r0_r1, du52, 154, i32, xy, a` |
  | 10 | 25 | `load r0_r1_r2_r3, du8, 0, i32, xyzw, a` |
  | ~5 each | 53–55 / 37–39 / 15 | `load`, `lstore`, `ldimm` |

- **0 mismatch / 0 unassembled / 0 disasm errors**: every shipped
  encoding reassembles to a superset containing its original word;
  nothing in the corpus is outside the supported encodings.

## Interpretation

For the 445 deterministic encodings the round trip is byte-identical
by construction. For the 110 the disassembled text is lossy in bits the
decoder itself treats as don't-care — a byte-identical guarantee for
those would require carrying those bits in the printed form (e.g. an
optional `;raw` suffix), which is a disassembler-format question, not
an assembler gap. No encoding in the shipped set fails to reassemble.

## Files

- `src/asahi/isa/test/asm.py` — spec-driven reassembler.
- `src/asahi/isa/test-roundtrip.py` — harness + report.

## Verification pass (2026-12-07, lane w7M, row R76 hand-check)

Fresh run at this commit (`python3 test-roundtrip.py test/cases.txt`):

```
555 cases: 445 identical, 110 ambiguous, 0 mismatch, 0 unassembled, 0 disasm errors
```

Same numbers as the receipt above; the result reproduces.

## Correction (2026-12-07, lane w88, Codex P2 finding)

The harness accepted every composed candidate word without re-decoding it,
while the Reassemble section above claims each candidate "verifies every
candidate by running it back through the real decoder". That word-level
check was missing: overlapping operand fields admit words whose individual
fields are valid but whose composition decodes as a different instruction
(for example `load r0, du64, 0, i32, x, a` assembling to a word that
decodes as `load r0_r1, du64, 0, i32, xy, a`). 409 such invalid candidates
were admitted, and 23 cases were classified ambiguous on the strength of
those invalid alternatives.

`test-roundtrip.py` now re-decodes each complete candidate word and keeps
it only when the decoded text and length match the requested form.
Corrected run at the same commit plus this fix:

```
555 cases: 468 identical, 87 ambiguous, 0 mismatch, 0 unassembled, 0 disasm errors
```

- **468 / 555 byte-identical** (was 445): the 23 misclassified cases move
  to identical — their extra candidates decoded to semantically different
  encodings and are no longer counted.
- **87 / 555 ambiguous** (was 110): every remaining alternative now
  provably re-decodes to the same text, so these are genuine lossy bits.
  Current groups: 58x bit 25 (`load r0_r1_r2_r3, du8, ... xyzw`), 28x
  bit 22 (`smpf ... auto_lod/gather_*`), 1x bit 4 (`ballot`).
- 0 mismatch / 0 unassembled / 0 disasm errors, unchanged.
