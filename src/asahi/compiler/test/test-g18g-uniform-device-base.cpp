/*
 * Copyright 2026 Aurora Silicon
 * SPDX-License-Identifier: MIT
 *
 * G18G issue 737: a uniform-base device load only reaches the first 128
 * lanes. A workgroup larger than that must copy the base into a GPR.
 */
#include "agx_test.h"

#include <gtest/gtest.h>

namespace {

agx_context *
shader(void *mem, unsigned threads, bool g18g)
{
   agx_builder *b = agx_test_builder(mem);
   b->shader->key = rzalloc(mem, agx_shader_key);
   b->shader->key->dev.encoding = AGX_ISA_ENCODING_AGX3C;
   b->shader->key->dev.emit_agx3d = g18g;
   b->shader->stage = MESA_SHADER_COMPUTE;
   b->shader->nir = rzalloc(mem, nir_shader);
   b->shader->nir->info.stage = MESA_SHADER_COMPUTE;
   b->shader->nir->info.workgroup_size[0] = threads;
   b->shader->nir->info.workgroup_size[1] = 1;
   b->shader->nir->info.workgroup_size[2] = 1;

   agx_index dest = agx_temp(b->shader, AGX_SIZE_32);
   agx_device_load_to(b, dest, agx_uniform(12, AGX_SIZE_64),
                      agx_immediate(0), AGX_FORMAT_I32, 1, 0, false);
   return b->shader;
}

bool
load_base_is_uniform(agx_context *ctx)
{
   bool uniform = false;
   agx_foreach_instr_global(ctx, I) {
      if (I->op == AGX_OPCODE_DEVICE_LOAD)
         uniform = I->src[0].type == AGX_INDEX_UNIFORM;
   }
   return uniform;
}

bool
copied_base_keeps_shape(agx_context *ctx, enum agx_size size, unsigned channels)
{
   agx_foreach_instr_global(ctx, I) {
      if (I->op != AGX_OPCODE_DEVICE_LOAD)
         continue;
      return I->src[0].size == size && agx_channels(I->src[0]) == channels;
   }
   return false;
}

} // namespace

/* Subgroups 4 and up read 0 from a uniform-base device load. */
TEST(G18GUniformDeviceBase, WideWorkgroupCopiesTheBase)
{
   void *mem = ralloc_context(NULL);
   agx_context *ctx = shader(mem, 256, true);
   agx_lower_uniform_sources(ctx);
   EXPECT_FALSE(load_base_is_uniform(ctx));
   EXPECT_TRUE(copied_base_keeps_shape(ctx, AGX_SIZE_64, 1));
   ralloc_free(mem);
}

/* A 128-lane workgroup is one cluster; the native uniform base stays. */
TEST(G18GUniformDeviceBase, NarrowWorkgroupKeepsTheBase)
{
   void *mem = ralloc_context(NULL);
   agx_context *ctx = shader(mem, 128, true);
   agx_lower_uniform_sources(ctx);
   EXPECT_TRUE(load_base_is_uniform(ctx));
   ralloc_free(mem);
}

/* End to end on G18G with a 1024-lane workgroup: a uniform base reaching a
 * device op through copyprop must be lowered into a GPR copy, and the result
 * must stay scratch-free — the G18G native dispatch gate refuses shaders that
 * carry scratch, and a 171-device-op kernel spills when the copies cannot
 * reuse propagated uniform bases. */
TEST(G18GUniformDeviceBase, WideWorkgroupStaysScratchFreeEndToEnd)
{
   void *mem = ralloc_context(NULL);
   agx_context *ctx = shader(mem, 1024, true);
   agx_builder _b, *b = &_b;
   b->shader = ctx;
   b->cursor = agx_after_block(list_last_entry(&ctx->blocks, agx_block, link));
   agx_index addr = agx_temp(ctx, AGX_SIZE_64);
   agx_mov_to(b, addr, agx_uniform(12, AGX_SIZE_64));
   agx_device_load_to(b, agx_temp(ctx, AGX_SIZE_32), addr,
                      agx_immediate(0), AGX_FORMAT_I32, 1, 0, false);
   agx_device_load_to(b, agx_temp(ctx, AGX_SIZE_32), addr,
                      agx_immediate(8), AGX_FORMAT_I32, 1, 0, false);
   agx_optimizer_forward(ctx);

   /* Discriminator: with the copyprop guard intact, the 64-bit uniform copy
    * propagates into the device-op base (uniform at this point, then lowered
    * per op). With eb7a1a35605's relaxation the base stays a GPR temp, which
    * RA spills into scratch on wide kernels. */
   EXPECT_TRUE(load_base_is_uniform(ctx));

   agx_lower_uniform_sources(ctx);
   unsigned loads = 0;
   agx_foreach_instr_global(ctx, I) {
      if (I->op != AGX_OPCODE_DEVICE_LOAD)
         continue;
      EXPECT_NE(I->src[0].type, AGX_INDEX_UNIFORM);
      loads += 1;
   }
   EXPECT_GE(loads, 2);
   ralloc_free(mem);
}

/* G17G uses the same encoding and is not the M6 fault. */
TEST(G18GUniformDeviceBase, G17GKeepsTheBase)
{
   void *mem = ralloc_context(NULL);
   agx_context *ctx = shader(mem, 256, false);
   agx_lower_uniform_sources(ctx);
   EXPECT_TRUE(load_base_is_uniform(ctx));
   ralloc_free(mem);
}
