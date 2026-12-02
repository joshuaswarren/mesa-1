/*
 * Copyright 2026 Aurora Silicon
 * SPDX-License-Identifier: MIT
 *
 * R75: AGX3 packer fuzzer. Builds small random AGX IR programs from the
 * integer/icmpsel core (the class that refused valid int64 div/mod shaders,
 * omarchy-mlx issue #662), packs them with agx3_pack_binary, and reports
 * refusals with reproducing seeds. A pack refusal on a shape the existing
 * tests pack today is a bug; the process exits nonzero when one is found.
 *
 * Usage:
 *   agx3_fuzz [iterations] [seed]   the fuzz loop
 *   agx3_fuzz --known-good          pack the tests' known-good program once
 */

#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <random>

#include "agx_test.h"
#include "agx_debug.h"
#include "agx3_pack.h"

/* The packer names refused instructions only when this flag is set; the full
 * backend sets it from AGX_MESA_DEBUG inside agx_compile_shader, which the
 * direct agx3_pack_binary call in this fuzzer never runs. Set it here. */
extern "C" int agx_compiler_debug;

namespace {

const enum agx_icond ICONDS[] = {
   AGX_ICOND_UEQ, AGX_ICOND_ULT, AGX_ICOND_UGT, AGX_ICOND_SEQ, AGX_ICOND_SLT,
   AGX_ICOND_SGT};
#define N_ICONDS ((unsigned)(sizeof(ICONDS) / sizeof(ICONDS[0])))

/* The AGX3 compact encodings carry a 6-bit register field; the passing tests
 * draw indices in 0..60. Stay inside the grounded range. */
agx_index
random_register(std::mt19937 &rng, enum agx_size size)
{
   /* 32-bit registers occupy an even-aligned pair of 16-bit slots (the tests
    * draw w0..w6, all even); 16-bit halves index the pair space directly and
    * the tested shapes reach r60. Stay inside the grounded ranges. */
   if (size == AGX_SIZE_32)
      return agx_register((rng() % 32) * 2, size);
   return agx_register(rng() % 64, size);
}

} /* namespace */

int
main(int argc, char **argv)
{
   unsigned iterations = (argc > 1) ? (unsigned)strtoul(argv[1], NULL, 0) : 1000;
   unsigned seed = (argc > 2) ? (unsigned)strtoul(argv[2], NULL, 0) : 12345;

   /* --known-good: pack the exact program from test-agx3-pack-binary.cpp's
    * 16-bit icmpsel case; a refusal here means the harness, not the packer. */
   if (argc > 1 && !strcmp(argv[1], "--known-good")) {
      void *mem = ralloc_context(NULL);
      agx_builder *b = agx_test_builder(mem);
      agx_shader_key key = {};
      key.dev.encoding = AGX_ISA_ENCODING_AGX3B;
      b->shader->key = &key;
      b->shader->stage = MESA_SHADER_COMPUTE;
      agx_mov_imm_to(b, agx_register(58, AGX_SIZE_16), 500);
      agx_icmpsel_to(b, agx_register(41, AGX_SIZE_16),
                     agx_register(60, AGX_SIZE_16), agx_register(58, AGX_SIZE_16),
                     agx_immediate(0), agx_immediate(1), AGX_ICOND_SLT);
      agx_stop(b);
      struct util_dynarray bin;
      util_dynarray_init(&bin, mem);
      bool ok = agx3_pack_binary(b->shader, &bin);
      printf("known-good pack: %s (%u bytes)\n", ok ? "OK" : "REFUSED",
             ok ? (unsigned)bin.size : 0u);
      return ok ? 0 : 1;
   }

   agx_compiler_debug = AGX_DBG_SHADERS;
   unsigned pack_refused = 0;

   for (unsigned it = 0; it < iterations; ++it) {
      std::mt19937 rng(seed + it);
      void *mem = ralloc_context(NULL);
      agx_builder *b = agx_test_builder(mem);
      agx_shader_key key = {};
      key.dev.encoding = AGX_ISA_ENCODING_AGX3B;
      b->shader->key = &key;
      b->shader->stage = MESA_SHADER_COMPUTE;

      unsigned n_instr = 1 + (rng() % 7);
      for (unsigned i = 0; i < n_instr; ++i) {
         /* Only shapes the existing agx3 tests pack today, with the register
          * indices as the random axis. A refusal on one of these is a bug;
          * everything wider stays a triage candidate. */
         switch (rng() % 3) {
         case 0: { /* icmpsel: the #662 class; same-size cmp and dest */
            enum agx_size sz = (rng() % 2) ? AGX_SIZE_16 : AGX_SIZE_32;
            agx_icmpsel_to(b, random_register(rng, sz),
                           agx_immediate(2), random_register(rng, sz),
                           agx_immediate((int)(rng() % 2)),
                           agx_immediate((int)(rng() % 2)),
                           ICONDS[rng() % N_ICONDS]);
            break;
         }
         case 2: /* iadd, 32-bit reg-reg */
            agx_iadd_to(b, random_register(rng, AGX_SIZE_32),
                        random_register(rng, AGX_SIZE_32),
                        random_register(rng, AGX_SIZE_32), 0);
            break;
         default: /* mov_imm: the compact ldimm ground is dest<32 even, imm<128 */
            agx_mov_imm_to(b, agx_register((rng() % 16) * 2, AGX_SIZE_32),
                           (int64_t)(rng() % 128));
            break;
         }
      }
      agx_stop(b);

      struct util_dynarray bin;
      util_dynarray_init(&bin, mem);
      if (!agx3_pack_binary(b->shader, &bin)) {
         fprintf(stderr, "REFUSED seed=%u iter=%u\n", seed, it);
         ++pack_refused;
      }
      ralloc_free(mem);
   }

   printf("agx3_fuzz: %u iterations, %u pack refusals\n", iterations,
          pack_refused);
   return pack_refused ? 1 : 0;
}
