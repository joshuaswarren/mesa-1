# AGX2 disassembler round-trip receipt — refresh (2026-12-19, lane wB1)

Row R76, re-run at current main `1833f5a9d92` ("receipts: R76 AGX2
disasm round-trip refresh on main (#95)"). First measure:
`receipts/2026-11-29-agx2-disasm-roundtrip.md` (w82, merged #89);
previous refresh `receipts/2026-12-15-agx2-disasm-roundtrip.md`
(w70, merged #95).

## Scope and method (unchanged)

- **Shipped set**: `src/asahi/isa/test/cases.txt` — 555 encoded
  instructions, unchanged since the first measure.
- **Spec**: `AGX2.xml` — unchanged since the first measure.
- **Harness**: `src/asahi/isa/test-roundtrip.py` + `test/asm.py` as
  merged in #89 with the w88 word-level re-decode fix — disasm →
  enumerate every word that re-decodes to the printed text → compare
  to the original bytes.

`git diff 99380d30d54..1833f5a9d92 -- src/asahi/` is empty: the ISA,
harness, spec and corpus are byte-identical to the commit w70 measured.
Only the #95 receipt commit landed on main in between.

Run:

```
cd src/asahi/isa && python3 test-roundtrip.py test/cases.txt
```

## Result at `1833f5a9d92`

```
555 cases: 468 identical, 87 ambiguous, 0 mismatch, 0 unassembled,
0 disasm errors
```

Identical to the w70 refresh and to the corrected counts in the first
receipt. Deterministic across `PYTHONHASHSEED` values 1, 42 and 12345.

The 87 ambiguous cases remain the documented don't-care bits invisible
to the printed form (58x bit 25 `load ... xyzw`, 28x bit 22 `smpf ...
auto_lod/gather_*`, 1x bit 4 `ballot` — see the first receipt's
correction section). Every original word is inside its reassembly
candidate set; nothing in the corpus is outside the supported
encodings.

## Notes for the next measure

- Still AGX2-only: `AGX3b/c/d.xml` and the G17G/G18G native witness
  corpus remain on the unmerged aurora/agx3 stack. When they land, the
  same harness generalises per the w70 note (24-byte AGX3d instruction
  form exceeds `test/disasm.py`'s 16-byte read window — the corpus
  round-trip wants a wider feed).
