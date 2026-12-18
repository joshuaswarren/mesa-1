# AGX2 disassembler round-trip receipt — refresh (2026-12-15, lane w70)

Row R76, re-run at current main `99380d30d54` ("ci: carry the
aurora-agent-policy workflow… (#93)"). First measure:
`receipts/2026-11-29-agx2-disasm-roundtrip.md` (w82, merged #89).

## Scope and method (unchanged)

- **Shipped set**: `src/asahi/isa/test/cases.txt` — 555 encoded
  instructions, byte-identical to the file w82 measured (no commits
  since).
- **Spec**: `AGX2.xml` — unchanged since the first measure.
- **Harness**: `src/asahi/isa/test-roundtrip.py` + `test/asm.py` as
  merged in #89 — disasm → enumerate every word that re-decodes to the
  printed text → compare to the original bytes.

Run:

```
cd src/asahi/isa && python3 test-roundtrip.py test/cases.txt
```

## Result at `99380d30d54`

```
555 cases: 468 identical, 87 ambiguous, 0 mismatch, 0 unassembled,
0 disasm errors
```

This matches the corrected counts in the first receipt's 2026-12-07
correction section (lane w88): the merged #89 harness re-decodes every
candidate word, so the pre-correction 445/110 split no longer applies.
The 87 ambiguous cases remain the documented don't-care bits invisible
to the printed form; every original word is inside its reassembly
candidate set (see the first receipt for the bit-position groups).

## Correction (2026-12-16, lane wB1)

This refresh originally quoted 445/110 — the pre-correction counts from
the first receipt's headline — instead of re-running the merged harness.
Independent re-run at `99380d30d54` on the merged code gives 468/87,
deterministic across `PYTHONHASHSEED` values; corrected above.

## Notes for the next measure

- The AGX3 tables (`AGX3b/c/d.xml`) and the G17G/G18G native witness
  corpus (`src/asahi/compiler/test/native/`) are not on main yet — they
  ride the unmerged aurora/agx3 stack. When they land, the same
  harness generalises: `ISA(ET.parse(xml).getroot())` loads any spec,
  but the corpus' 24-byte AGX3d instruction form exceeds
  `test/disasm.py`'s 16-byte read window, so the corpus round-trip
  wants a wider feed.
