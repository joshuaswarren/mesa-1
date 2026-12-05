/*
 * Copyright 2026 Joshua Warren
 * SPDX-License-Identifier: MIT
 *
 * Unit test for the noop drm-shim's GET_PARAMS handler. The kernel
 * contract is a copy bounded by min(user size, kernel struct size):
 * the kernel never writes bytes past its own struct, so a caller that
 * queries with an extended reply buffer keeps its own (usually
 * zero-initialised) tail. The shim used to assert an exact size and
 * would have read past its static params on an extended query.
 */

#include <assert.h>
#include <stdint.h>
#include <string.h>

/* Include the shim source so the static ioctl handler is reachable. */
#include "asahi_noop.c"

int
main(void)
{
   /* Legacy-sized query fills the whole struct. */
   struct drm_asahi_params_global out;
   memset(&out, 0xAA, sizeof(out));

   struct drm_asahi_get_params gp = {
      .param_group = 0,
      .pointer = (uintptr_t)&out,
      .size = sizeof(out),
   };
   assert(asahi_ioctl_get_param(-1, DRM_ASAHI_GET_PARAMS, &gp) == 0);
   assert(out.gpu_generation == 13);
   assert(out.gpu_variant == 'G');

   /* Extended query (newer userspace struct with tail fields the shim
    * does not know): the payload lands and the tail keeps the caller's
    * bytes — the kernel never writes them. */
   struct {
      struct drm_asahi_params_global base;
      uint64_t memory_limit;
      uint64_t client_memory_limit;
   } ext;
   memset(&ext, 0xAA, sizeof(ext));

   gp.pointer = (uintptr_t)&ext;
   gp.size = sizeof(ext);
   assert(asahi_ioctl_get_param(-1, DRM_ASAHI_GET_PARAMS, &gp) == 0);
   assert(ext.base.gpu_generation == 13);
   assert(ext.base.gpu_variant == 'G');
   assert(ext.memory_limit == 0xAAAAAAAAAAAAAAAAull);
   assert(ext.client_memory_limit == 0xAAAAAAAAAAAAAAAAull);

   /* Older userspace with a smaller buffer gets a truncated copy and
    * no write past gp->size. */
   memset(&out, 0xAA, sizeof(out));
   gp.pointer = (uintptr_t)&out;
   gp.size = sizeof(out) - 8;
   assert(asahi_ioctl_get_param(-1, DRM_ASAHI_GET_PARAMS, &gp) == 0);
   assert(out.gpu_generation == 13);
   assert(((const uint8_t *)&out)[sizeof(out) - 1] == 0xAA);

   return 0;
}
