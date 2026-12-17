# AGX2 disassembler round-trip receipt — refresh (2026-12-17, lane w7Z)

Row R76, re-run at current main `99380d30d54` (unchanged since the
2026-12-15 refresh — no commits to `src/asahi/isa/` since #89 merged
2026-12-07). Prior receipts: `2026-11-29-agx2-disasm-roundtrip.md`
(w82, merged #89, corrected counts via w88) and
`2026-12-15-agx2-disasm-roundtrip.md` (w70, PR #95, wB1 correction).

## Scope and method (unchanged)

- **Shipped set**: `src/asahi/isa/test/cases.txt` — 555 encoded
  instructions (sha256 `4e6a03b1…67bbe`).
- **Spec**: `AGX2.xml` (sha256 `4d90bdd8…a0209b`) — unchanged since
  the first measure.
- **Harness**: `test-roundtrip.py` + `test/asm.py` + `test/disasm.py`
  as merged in #89 (sha256 `f41c9188…`, `cc9b5a8a…`, `fb223678…`).

Run:

```
cd src/asahi/isa && python3 test-roundtrip.py test/cases.txt
```

## Result at `99380d30d54`

```
555 cases: 468 identical, 87 ambiguous, 0 mismatch, 0 unassembled,
0 disasm errors
```

Reproduces wB1's corrected counts exactly. Deterministic across
`PYTHONHASHSEED` 0 / 1 / 42 and the unseeded run — four identical
results. Ambiguous breakdown reported by the harness:

| cases | free bits | example |
|------:|-----------|---------|
| 58 | 25 | `load r0_r1_r2_r3, du8, 0, i32, xyzw, a` (2 words) |
| 28 | 22 | `smpf r4_r5_r6_r7, ts0, ss1, r4, u10l, 2d, xyzw, lod_min, a` |
| 1 | 4 | `ballot r54, r17, r21, ieq` |

Every ambiguous bit is invisible to the decoder by construction — each
candidate word is verified through the real decoder, so the free bits
are reserved / don't-care positions the printed form provably cannot
recover. Zero cases fall outside supported encodings.

## Notes for the next measure

- Unchanged from w70: the AGX3 tables (`AGX3b/c/d.xml`) and the
  G17G/G18G native witness corpus still ride the unmerged aurora/agx3
  stack; the corpus' 24-byte AGX3d instruction form exceeds
  `test/disasm.py`'s 16-byte read window, so the corpus round-trip
  wants a wider feed when they land.
- Wall time ~1.3 s on this host (x86_64); pure-Python harness, no
  build required.
