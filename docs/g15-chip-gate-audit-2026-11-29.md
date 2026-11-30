# G15 chip-gate audit: `hk_physical_device.c` + `hk_device.c`

Date: 2026-11-29. Author lane: w99 (Q-99).

## Audited tree

`origin/main` (`036f3edee64`) carries the upstream hk driver: its copies of
`src/asahi/vulkan/hk_physical_device.c` (1524 lines) and `hk_device.c` (515
lines) contain no chip-gated feature predicates — the only `gpu_generation`
use is a device-name format string. The fork's gate-rich driver lives on the
open PR lineage heads, which do not share a merge-base with each other
(24↔49↔52 diverge at different upstream commits). This audit pins the head
with the most developed copies of both files:

- Branch `wB1/m3-02-coopmat-gen15` (PR #24), head `4d95e62525`
  ("hk: gate gen-15 cooperative-matrix exposure behind HK_COOPMAT_GEN15"),
  `hk_physical_device.c` 2917 lines, `hk_device.c` 1525 lines.

Every line number below refers to that head. Predicate truth values come from
`src/asahi/lib/tests/test-chip.c`'s frozen truth table and
`agx_chip_caps.h`'s `AGX_CHIP_CAPS` rows on the same head.

## The gen-15 family is five identities, not one

`enum agx_chip` has G15P, G15G, G15S, G15C, G15D; all parse to
`gpu_generation = 15` (`agx_chip.h:760`). They split:

| Identity | ISA encoding | CS generation | `native_agx3` | `native_g15` | driver-supported | caps |
|---|---|---|---|---|---|---|
| G15P | AGX2 | 4 (distinct) | no | no | **no** | none |
| G15G | AGX3B | G15 | yes | yes | yes | `AGX_CAPS_NATIVE` |
| G15S | AGX3B | G15 | yes | yes | yes | `AGX_CAPS_NATIVE` |
| G15C | AGX3B | G15 | yes | yes | yes | `AGX_CAPS_NATIVE` |
| G15D | AGX3B | G15 | no | no | **no** | `COOPERATIVE_MATRIX` only |

G15G, G15S and G15C pass `agx_chip_driver_supported` (truth digit `1` in the
`01110` G15 group; G15C carries `AGX_CAPS_NATIVE` and is absent from the
"recognised but not admitted" list in `agx_chip_caps.h`), so the G15 column
in every table below means **G15G/G15S/G15C** — the native triple — unless
a cell says otherwise. G15P and G15D never reach the vulkan files.

## Named gates in the row

### gen-14 `cdm_flush` — two predicates, G15 answered differently by each

- `agx2_cdm_barrier_default_word(chip, gpu_generation)`
  (`agx_chip.h:827`), consumed at `hk_device.c:1127-1129` into
  `dev->cdm_barrier_default_mask`: returns the reduced `0x1ff` word only for
  `G13G || G13X || (G14X && gpu_generation == 14)`. **G15 excluded** — every
  G15 part keeps `AGX_CDM_BARRIER_FULL_WORD`. Deliberate: the reduced set is
  a measured AGX2 die property, and G15's tracked-dependency flush is its
  own form.
- `agx_chip_cdm_wide_visibility(chip)` (`agx_chip.h`), consumed at
  `hk_device.c:1084` while packing `dev->host_alias.flush_word`: true iff
  `native_g15`. **G15G/G15S/G15C admitted — they are the predicate.** This is the
  gen-15 `cdm_flush` analogue: the G15 encoder's memory-dependency word
  `0x600215fe`, not the gen-14 flags-5 barrier.
- `agx_cdm_ordering_memory_scope(dev)` (`agx_device.h:570`), consulted at
  `hk_device.c:1078`: `num_dies > 1 && g17_m5 && has_record(CDM_ORDERING_FLUSH_MEMORY)`.
  **G15 excluded** (M5-only, multi-die only).

### coopmat — G15G/G15S silently excluded behind an env var

`hk_physical_device.c:2300-2305`:

```c
const bool coopmat_exposed =
   agx_chip_cooperative_matrix_supported(pdev->dev.chip) &&
   (!agx_chip_native_g15(pdev->dev.chip) ||
    debug_get_bool_option("HK_COOPMAT_GEN15", false));
```

`agx_chip_cooperative_matrix_supported` is true for G15G/G15S/G15C/G15D
(the AGX3B 8x8 matmad is real), so `KHR_cooperative_matrix` — and
`KHR_shader_bfloat16` at :2313, which follows the same gate — is **off by
default on G15G/G15S/G15C, admitted only under `HK_COOPMAT_GEN15=1`**.
(G15D satisfies the `!native_g15` disjunct and would be exposed by default,
but it is not driver-supported.) The
comment at :2294-2300 documents the reason (the M3 CDM flush is the
distinct G15 form, not the gen-14 barrier the qualification receipts were
taken beside), and `test-chip.c` rows 166-169 freeze both halves of the
predicate — but nothing at runtime tells a user the extension exists and
is held back. G15P is excluded structurally (`cooperative_matrix_supported`
= 0). `NV_cooperative_matrix2` at :2319 is `g17_m5`-only: **excluded**.

Feature bits at :517-531 (`cooperativeMatrix*`) inherit the same gate via
`supported_extensions`.

### hoist flags — `AGX_CAP_COMPUTE_HOIST_LOAD_ADDRS` and siblings: G15 gets none

The hoist flags enter through `compiler_key` (built at
`hk_physical_device.c:1166`, consumed in `agx_compile.c:16563` and
`agx_insert_waits.c:151`). From `AGX_CHIP_CAPS`:

- `AGX_CAP_COMPUTE_HOIST_LOAD_ADDRS` — **G14X only. G15 excluded.**
- `AGX_CAP_COMPUTE_SMART_WAITS` — **G14X only. G15 excluded.**
- `AGX_CAP_COMPUTE_SKIP_PRESSURE_SCHED`, `AGX_CAP_FOLD_SHARED_OFFSETS`,
  `AGX_CAP_CDM_DEFER_FLUSH`, `AGX_CAP_PREAMBLE_BASES_LOW` — G13G/G13X
  (offset-fold also G14X). **G15 excluded.**

All are measured-die compiler optimizations; exclusion means the
conservative defaults run on G15, not a missing feature. But no site in
either file names the gap.

## Every other gate in the two files, by G15 verdict

### `hk_physical_device.c`

| Line(s) | Predicate / site | G15 verdict |
|---|---|---|
| :75 | `gpu_generation` into `hk_hash_device_generation_contract` | Not a gate — cache-UUID hash input |
| :152-153 | `native_agx3 = (agx_chip_native_agx3 && gen > 15) \|\| g17_m5` | **Silent exclusion**: the G15 triple is `native_agx3` but `gen > 15` is false for the whole family, demoting them off the native extension profile — see below |
| :271 | `.KHR_unified_image_layouts = native_agx3` | Excluded via :152 |
| :288 | `.EXT_conditional_rendering = native_agx3` | Excluded via :152 |
| :297 | `.EXT_depth_clip_control = agx_chip_has_depth_clip_control` | Admitted (`!hal300_path`) |
| :301-302 | `.EXT_descriptor_buffer = AGX_CAP_DESCRIPTOR_BUFFER` | Admitted (in `AGX_CAPS_NATIVE`) |
| :311-312 | `.EXT_fragment_shader_interlock = !hal300 \|\| g17_m5` | Admitted |
| :331 | `.EXT_memory_budget = native_agx3` | Excluded via :152 |
| :357 | `.EXT_sample_locations = chip != G18G` | Admitted |
| :161-163 | `ray_query = false` | Uniformly off (all chips) |
| :418-420 | `taskShader = ext && (G17P \|\| (g17_m5 && m5_task_record))` | Excluded |
| :421 | `meshShader = supported_extensions->EXT_mesh_shader` | Excluded (ext gate below) |
| :425-426 | `multiviewMeshShader = G17P && ext` | Excluded |
| :429-430 | `meshShaderQueries = !g17_m5 && ext` | Excluded via ext gate |
| :483-484 | `sparseResidencyImage3D = AGX_CAP_SPARSE_RESIDENCY_3D` | **Excluded** — `AGX_CAPS_NATIVE` lacks the bit (G17P/AGX2 only) |
| :496 | `storageInputOutput16 = !hal300 \|\| g17_m5` | Admitted |
| :517-531 | `cooperativeMatrix*` feature bits | Inherit the :2302 env gate |
| :570-578 | `accelerationStructureCaptureReplay / IndirectBuild / HostCommands` | Excluded (`!g17_m5`, and the ext itself is M5-only at :2287-2290) |
| :1013 | `if (agx_chip_native_agx3)` property block (geom/tess notes) | Admitted — the bare predicate, not the :152 var |
| :1138, :1144 | `descriptor_generation` (gen 9), `agx3_path` (texel-buffer view) | Admitted |
| :1147 | `mesh_threads = G17P ? 256 : 1024` | Default arm (1024) — G17P-only tighter value |
| :1152 | sampleCounts `\|= g17_m5 ? VK_SAMPLE_COUNT_8` | Excluded (no 8-bit flag) |
| :1160 | `native_or_g18g ? 1_BIT …` MSAA arm | Admitted |
| :1168 | `encoding = agx_chip_isa_encoding` | Admitted (reports AGX3B; G15P would report AGX2) |
| :1183 | `max_vgt_output_components = G17P ? 128 : 116` | Default arm (116) |
| :1208-1209 | `maxViewportDimensions[2] = (G17P \|\| G16G \|\| g17_m5) ? 2048 : 16384` | Full 16384 — admitted |
| :1231-1234 | `maxStorageBufferRange = enc==AGX2 \|\| enc==AGX3B ? UINT32_MAX : …` | Admitted (AGX3B arm) |
| :1240 | `sparseAddressSpaceSize = g17_m5 ? …` | Excluded (M5 sizing) |
| :1248 | `maxBoundDescriptorSets = gpu_generation <= 15 ? 8 : HK_MAX_SETS` | **Admitted but capped**: the entire family sits in the `<= 15 → 8` class; this is the one `gpu_generation` comparison that names G15 correctly |
| :1279-1285 | G17P ray-recursion depth, SBT alignment | Default arms — excluded |
| :1307-1308 | `maxVertexInputAttributes = agx_max_vertex_attribs` | Admitted via compiler_key |
| :1450 | `sparseResidencyStandard3DBlockShape = false` (G13 comment) | Uniformly off |
| :1469 | `meshAndTaskShaderDerivatives = G17P && meshShader` | Excluded |
| :1499-1501 | `shaderDenormPreserveFloat32 = agx_chip_has_fp32_denorm_preserve` | Admitted (AGX3B + native_or_m5) |
| :1508 | comment: G13-G15 RTE rounding shares upstream behavior | Admitted |
| :1544-1547 | `filterMinmax* = sampler_generation == GEN5` | **Excluded** — G15 sampler gen is GEN4/GEN4_HAL200 class (truth row `30000`: only G15P reads gen 3; the value 3 is GEN5's enum index, but G15P is driver-unsupported anyway, so no shipped G15 device exposes filter-minmax) |
| :1561 | G17P mesh conditional | Excluded |
| :1669 | `!g17_m5` sub-feature | Admitted |
| :1804-1811 | g17_m5 / G17P blocks | Excluded |
| :1819-1825 | quad-control gate (`G13G/G13X/G14G/G14X` list, then `agx_chip_has_shader_quad_control`) | Admitted — `isa==AGX2 \|\| agx3_shader_quad_control(native_or_m5)` |
| :2063 | `gpu_generation`, `gpu_variant` in `HK_G%u%c_` renderer/cache id | Not a gate — naming |
| :2287-2290 | `g17_m5` → `KHR_acceleration_structure`, `KHR_deferred_host_operations` | Excluded |
| :2320 | `EXT_mesh_shader = g17_m5 && RENDER_RESOURCES_V2`, :2329 `G17P → true` | Excluded |
| :2325 | `EXT_sampler_filter_minmax = GEN5` | Excluded (same predicate as :1544) |
| :2426 | `agx_chip_native_agx3` → `VK_QUEUE_SPARSE_BINDING_BIT` arm | Admitted |
| :2750 | `max_size = (COMPUTE_MATRIX feature && enc==AGX3C) ? 16 : 8` | Capped at 8 — AGX3B lacks the 16x16 GEMM; admitted at the 8x8 level |
| :2792-2794 | `f16_accum = enc==AGX2 \|\| enc==AGX3B` | Admitted |

### `hk_device.c`

| Line(s) | Predicate / site | G15 verdict |
|---|---|---|
| :64-67, :86 | `g17_m5` in the PREWARM macro + `LIBAGX_WRITE_U32S` | Excluded from the M5 arm; the whole prewarm runs for the G15 triple via the `native_or_m5` gate at :1279 through the g17p-cache path |
| :95-103 | `hk_perf_options` debug table (`notess`…`fullcdmbarrier`) | Not chip-gated — `fullcdmbarrier` forces the full word on every chip including G15 |
| :117-126 | `sampler_heap_element_size` (G15 → 32 B) and `sampler_count = native_agx3 ? 2 : 1` | Admitted — G15's 32-byte sparse heap element is the table's native answer |
| :140-141 | `cs_generation == AGX2` txf_sampler pack | G15 takes the `memset` arm (correct — native parts pack via `hk_pack_native_txf_sampler`) |
| :150-156 | `hk_pack_native_txf_sampler` failure → `VK_ERROR_FEATURE_NOT_PRESENT` | Admitted (device init hard-fails if the native pack is unsupported) |
| :162, :291-303 | `agx3_path` → native sampler/table init + reserved texel-fetch descriptor | Admitted |
| :270, :282-283 | table sizes `native_agx3 ? 4096 : hal300 ? 2048 : 1024` | 4096 — admitted |
| :874 | `agx_chip_native_indirect_compute` → build grid helpers | Admitted (quirk covers G15G/S/C) |
| :1073-1077 | `host_alias.trace = g17_m5 && …`; `may_alias_memory && g17_m5` memory-scoped barrier | Excluded — `ordering_memory_scope` is M5 multi-die only |
| :1081-1088 | `wide_visibility = agx_chip_cdm_wide_visibility` in `agx3_cdm_barrier_pack` | **Admitted — the G15-specific flush** |
| :1127-1129 | `cdm_barrier_default_mask = agx2_cdm_barrier_default_word(chip, gen)` | Full word — see "gen-14 cdm_flush" above |
| :1134-1136 | `disable_border_emulation && !native_agx3` → `HK_PERF_NOBORDER` | The G15 triple keeps real border emulation (native parts exempt from the drirc disable) |
| :1188 | `(g17_m5 \|\| hk_sparse_texel_residency_from_map) && sparseResidencyBuffer` | Second disjunct is a kernel-feature probe, not a chip gate; M5 arm excluded |
| :1229-1239 | `agx3_path` → `sampled_images` table + `hk_set_null_native_texture(desc_gen 9)` | Admitted |
| :1279 | `native_or_m5` → `hk_g17p_prewarm_poly_kernels` | Admitted |
| :1372, :1404, :1450, :1503 | teardown mirrors of the same `g17_m5` / `agx3_path` gates | Consistent with init |

## Verdict

**G15 is not silently excluded from the device — it is silently excluded
from three distinct tiers of admission:**

1. **Admission itself**: `agx_chip_driver_supported` admits exactly the
   native triple G15G/G15S/G15C. G15P — an AGX2-encoding member of the
   family that carries zero caps — and G15D are never opened. A G15P or
   G15D board presents as "no device", not "device without feature X".
2. **Extension profile**: `hk_physical_device.c:152`'s
   `native_agx3 && gpu_generation > 15` conjunct demotes the G15 triple to the AGX2
   extension profile — `KHR_unified_image_layouts`,
   `EXT_conditional_rendering` and `EXT_memory_budget` go dark on every
   gen-15 part the driver opens, with no comment at the site (the
   comment speaks of keeping "the upstream AGX2 profile", which the
   conjunct does implement — G15 just lands on the wrong side of it).
3. **Cooperative matrix**: structurally supported by the truth table and
   caps, defaulted off at :2302 pending an M3 receipt, reachable only via
   `HK_COOPMAT_GEN15=1`.

**What does admit G15 today**: the entire native-AGX3B base — `agx3_path`
init, indirect compute + grid helpers, native sampler/texture descriptors,
quad control, FP32 denorm preserve, the 8-descriptor-set limit, descriptor
buffers, depth-clip control, prewarmed geometry kernels — plus the one
place where G15 is the predicate rather than the exception:
`agx_chip_cdm_wide_visibility`, the `0x600215fe` tracked-dependency flush
that substitutes for the gen-14 `cdm_flush` barrier word.

**Compiler-side hoist/smart-wait flags** (`HOIST_LOAD_ADDRS`,
`SMART_WAITS`, `SKIP_PRESSURE_SCHED`, `FOLD_SHARED_OFFSETS`,
`CDM_DEFER_FLUSH`) are G13/G14X-only; G15 runs the unoptimized defaults
with no site in these files naming that gap.
