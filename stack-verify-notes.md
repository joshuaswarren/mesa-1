
## RESOLVED (2026-11-28): byte-pin toolchain divergence root-caused and fixed

The GCC↔clang byte-pin divergence was **test-harness arg-eval order**, not
compiler nondeterminism. Bisected by relinking the test binary with each
archive independently swapped between GCC-12 and clang-23 object sets:
the test TU (`test_test-agx3-graphics-compile.c.o`) alone flips the emitted
bytes; libnir / libasahi_compiler / libmesa_util are all
toolchain-deterministic.

Mechanism: `build_fs_divergent_quad_loop` and `build_fs_vkcube_fragment_main`
pass multiple instruction-creating `nir_*` calls as args of one call
(`nir_vec4`, `nir_vec3`, `nir_cross3`, `nir_fmul`, `nir_ffma`). Unspecified
arg-eval order → different NIR creation order → shifted SSA numbering →
different packed bytes (identical semantics).

Fix: hoist nested calls into sequenced statements, in the order that
reproduces the clang-authored pins. GCC build now emits the pinned 232 and
506 byte streams exactly; clang-compiled patched TU verified identical.
Landed as PR #38 (branch `wB2/int2-test-eval-order`, off int2 head
3942a137). Latent fragility remains in other nested-call sites in the file
(currently agreeing across toolchains) and inside nir_builder.h helpers —
noted in the PR body.

Earlier "uninit memory / pointer-hash" hypotheses were wrong: per-binary
determinism + O0==O2 + MALLOC_PERTURB_ invariance were all consistent with
unspecified arg-eval order baked into the compiled test object.

## Flaky-pin follow-up (2026-11-28, pass 11)
- Instrumented `g17p_sample_mask_input_protocol` failure print with every asserted
  field (moff/msize/pre/sknown/shalfs/proto/scratch); instrumented source kept at
  /tmp/wB2-test-gfx-instrumented.c.
- 460 consecutive runs of agx3_graphics_compile_test on stack-verify: ZERO
  recurrences. Original flake rate can't be bounded tighter than ~1/460.
- Locus analysis: ctx is rzalloc'd per function compile and ralloc_free'd after —
  no cross-compile staging_halfs/known leak. `agx3_staging_known=false` sites
  (agx3_pack_binary.c:12944/13026) are texture-op bookkeeping else-branches; this
  shader has no texture ops. Most plausible remaining mechanism: hash/pointer-order
  sensitivity inside a pass feeding part.info bookkeeping (ASLR varies per run;
  emitted bytes stayed identical when it failed).
- If it recurs: rebuild test with instrumented print, run loop; the printed field
  set now identifies which assert flickers.

## vk/d3d12 coverage-gap pass (2026-11-28, pass 12)
- Prior sweep covered only src/asahi/{compiler,lib,gallium}. Corrected scan found
  ~250 multi-direct-creator sites in vulkan/, d3d12/, dxil/, clc + d3d12 tests —
  19 files, zero overlap with open PRs. tests/frozen17 excluded (byte-pinned).
- arg-order-transform.py now durable at ~/scratch/wB2/arg-order-transform.py.
- LIVE BUG FIXED: nested splices corrupted decl bodies + final pass — a splice
  contained in another splice was applied at original coordinates after the outer
  region had already been rewritten (e.g. hk_nir_ray_tracing.c produced
  `nir_fmax(b, _ao131;`). Fix: only apply top-level splices (not contained in any
  other splice) in both decl-body building and the final output pass.
- Committed 2c50ae2029119 on wB2/int2-eval-order-vk-d3d12, PR #45 vs m6-g18g-int2.
- Verification: cc -fsyntax-only on all 18 files clean. Needed: generated
  hk_entrypoints.h via vk_entrypoints_gen.py into /tmp/wB2-stubs, plus Debian
  directx-headers extracted to /tmp/dxheaders (wsl/winadapter.h, directx/*).
  Relaxations: -Wno-pointer-arith, -Wno-vla (pre-existing upstream patterns only).
  d12_pipeline.c: transformed-vs-orig error sets identical (ID3D12Device15 absent
  from directx-headers 1.606.4 — system header version gap).
- Watch: a stray `git bisect start` had fired earlier in this worktree — bisect
  state now reset. If HEAD shows unexpected branch, `git branch --show-current`.
- Stream boundary unchanged: agx_compile.c (11 nir + 10 agx sites) behind #30.
