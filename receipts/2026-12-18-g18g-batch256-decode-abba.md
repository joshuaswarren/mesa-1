# G18G CDM stream launch cap 64 -> 256: matched ABBA on real decode (m6)

Lane w7Y, 2026-12-18. Supports the `HK_G18_BATCH_LAUNCHES` 64u -> 256u
raise in `src/asahi/vulkan/hk_g18_batch.h`.

- Machine: m6, Apple M6 G18G B1, kernel 7.3.0-m6-union+, driver lineage
  aurora-7.3.0-6 (`3f330c9770`).
- Workload: real omarchy-mlx decode, `dec_harness.py` A4 contract —
  Qwen3-4B-Instruct-2507-4bit (snapshot 50d42775), ctx 512, greedy
  argmax, 128 tokens, tok/s = 127/(t127-t0).
- Arms: `stock` = installed driver (cap 64, no env knob); `p64`/`p256`/
  `p512` = env-knob test build `w7Y/r19-g18-batch-env` @ `3b1de47a22c`
  (same code site as this PR, `HK_G18_BATCH` env overrides the cap).
  stock ~ p64 confirms env=64 represents shipped behavior.
- Ordering: palindromic leg order p64,p256,p512,stock,stock,p512,p256,
  p64 x4, `flock /tmp/m1-gpu.lock`, rc=0 on every leg.

## Decode legs (median tok/s, 8 legs per arm)

| arm | legs (tok/s) | median |
|---|---|---:|
| p64 | 35.77 36.56 35.54 36.50 36.62 36.01 36.61 35.73 | 36.26 |
| p256 | 40.74 41.20 40.53 41.40 41.14 41.05 40.52 40.61 | 40.90 |
| p512 | 39.89 41.02 40.76 40.76 40.80 40.36 41.08 41.29 | 40.78 |
| stock | 35.80 35.98 35.50 35.83 35.90 35.44 36.81 36.40 | 35.87 |

- 256 vs 64: +12.8% median. Every 256/512 leg (min 40.36) beats every
  64/stock leg (max 36.81): full separation.
- 512 adds nothing over 256 (40.78 vs 40.90) and exceeds the
  historically probed 10-256 band, so it is not taken.

## Bit-exactness

Greedy output-ids sha256 `45cae18f27d553b9` identical on stock, 64, 256
and 512 arms (32-token ids probe; first tokens
`[315, 9625, 12033, 304, 60286, 487]`).

## Head-build verification leg

`113d0fb8762` (this PR head) built on m6, cap 256 compiled in, no env:
A4 run median 40.89 tok/s, prefill 170.6 tok/s — matches the env-knob
256 arm. Earlier leg on `b22451d1b5e` (same cap site, before the test/
comment fixes): 40.69 tok/s.

## Prefill at 256 (env-knob arms, dec_harness prefill_tps, 16 tokens)

| ctx | b64 legs / median | b256 legs / median |
|---|---|---|
| 512 | 169.8 169.8 169.7 -> 169.8 | 170.6 170.6 170.4 -> 170.6 |
| 2048 | 110.1 110.1 110.1 -> 110.1 | 110.0 109.8 110.1 -> 110.0 |

Prefill does not regress at 256 at either size (-ub equivalents are not
applicable to omarchy-mlx; these are full ctx 512/2048 prefills through
the same Vulkan stack).

## Large flat grids (historical G18_RECOVERY_PB stall class)

`cdm_turnaround_vk` ssbo_touch on `b22451d1b5e` (cap 256 compiled in,
same driver code as the PR head - the amend moved comments/tests only),
under the GPU lock, all completed without wedge or timeout:

| dispatches | groups | wall | us/disp |
|---:|---:|---:|---:|
| 260 | 512 | 2.58 ms | 9.92 |
| 1200 | 1024 | 12.86 ms | 10.72 |
| 260 | 4096 | 6.68 ms | 25.70 |

`mismatches=1024` on these legs is a probe artifact, not data loss: the
shader does `d[gid % 1024] += 1` non-atomically, so at groups*128 > 1024
many invocations alias each slot and race; the disps+1 contract only
holds at groups <= 8 (the groups=8 legs verify clean, mismatches=0).

## Journal

`journalctl -k` over 11:00-11:30 (all legs): zero `G18_RECOVERY_PB`,
zero `G18_APP_JOB_FAILED`, zero EIO lines. `G18_APP_COMPUTE_WAIT
ms=1000` progress lines appear during pp2048 prefill on both arms —
patient-wait diagnostics, not recovery events; every submit completed.

## Probe corroboration

`cdm_turnaround_vk`, 200 dependent ssbo_touch dispatches at groups=8,
env-knob build: 16.3 us/disp at 64 -> 7.0 at 256 (57% cut), identical
buffer digest.

## At-head re-verification (w7C review)

The first ABBA ran on the env-knob build based on 6f9c4c547a8, 236
commits behind this PR's base (3f330c97708, which itself reorders
same-queue semaphore waits and rebases in-slice CDM dependencies). The
same four-site HK_G18_BATCH knob was re-applied on top of the PR head
code (113d0fb8762, code-identical to 5be91cdb6e7; the intervening amend
moved the receipt only) and the palindromic ABBA re-run on m6, 6
legs/arm, same A4 contract:

| arm | legs (tok/s) | median |
|---|---|---|
| env 64 | 34.92 36.35 35.71 36.12 36.54 36.08 | 36.10 |
| env 256 | 40.01 40.60 40.49 41.11 40.62 40.78 | 40.61 |
| env 512 | 39.93 41.01 40.86 41.11 41.41 40.62 | 40.94 |
| stock (aurora-7.3.0-6) | 36.01 35.35 35.91 35.54 35.91 36.65 | 35.91 |

256 vs 64 = +12.5% at the head base; min 256 leg (40.01) > max 64 leg
(36.54), zero overlap. Stock matches the env=64 arm again. ids_probe on
this build: output-ids sha256 45cae18f27d553b9 for batch 64, 256 and
512 - the same digest as the old-base run. The 64->256 win reproduces
on the head's own base; the intervening CDM reorder does not change
the result.
