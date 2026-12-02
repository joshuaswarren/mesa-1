/*
 * G18G compute plan of one batched CDM stream, shared by the user dispatch
 * path, the precompiled helper path and the offline test.
 *
 * Pure C on purpose: no Mesa headers, so the test links the production code.
 */
#ifndef HK_G18_PLAN_H
#define HK_G18_PLAN_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include "drm-uapi/asahi_drm.h"

/* Bit0 (main staging known) holds for the stream only if every launch holds
 * it. The kernel requires bit2 (constant staging known) exactly when bit1
 * (constant program present) is set, so both OR, as does bit3 (local
 * geometry unknown), which then requires zero dims. */
#define HK_G18_PLAN_KNOWN_FLAGS 0x1u
#define HK_G18_PLAN_LOCAL_UNKNOWN 0x8u

static inline uint32_t
hk_g18_plan_max(uint32_t a, uint32_t b)
{
   return a > b ? a : b;
}

/* Fold one launch into the plan of the stream it joins. The kernel sizes the
 * stream's pool, SMA and counters from these words alone, so a later small
 * launch (job 131: 1024-thread launches, then a small helper) must never
 * shrink what earlier launches declared. Local dims come whole from the
 * largest x*y*z launch: a per-axis max can exceed the 1024-thread bound. */
static inline void
hk_g18_plan_merge(struct drm_asahi_g18_compute_resources *plan, bool first,
                  const struct drm_asahi_g18_compute_resources *launch)
{
   if (first) {
      *plan = *launch;
      return;
   }

   const uint64_t prod = (uint64_t)launch->local_size[0] *
                         launch->local_size[1] * launch->local_size[2];
   const uint64_t prev = (uint64_t)plan->local_size[0] *
                         plan->local_size[1] * plan->local_size[2];
   if (prod >= prev) {
      plan->local_size[0] = launch->local_size[0];
      plan->local_size[1] = launch->local_size[1];
      plan->local_size[2] = launch->local_size[2];
   }

   plan->flags = (plan->flags & launch->flags & HK_G18_PLAN_KNOWN_FLAGS) |
                 ((plan->flags | launch->flags) & ~HK_G18_PLAN_KNOWN_FLAGS);
   if (plan->flags & HK_G18_PLAN_LOCAL_UNKNOWN)
      memset(plan->local_size, 0, sizeof(plan->local_size));
   plan->registers_16 = hk_g18_plan_max(plan->registers_16,
                                        launch->registers_16);
   plan->scratch_bytes = hk_g18_plan_max(plan->scratch_bytes,
                                         launch->scratch_bytes);
   plan->spectpr_scratch_bytes = hk_g18_plan_max(
      plan->spectpr_scratch_bytes, launch->spectpr_scratch_bytes);
   plan->staging_16 = hk_g18_plan_max(plan->staging_16, launch->staging_16);
   plan->constant_registers_16 = hk_g18_plan_max(
      plan->constant_registers_16, launch->constant_registers_16);
   plan->constant_scratch_bytes = hk_g18_plan_max(
      plan->constant_scratch_bytes, launch->constant_scratch_bytes);
   plan->constant_staging_16 = hk_g18_plan_max(plan->constant_staging_16,
                                               launch->constant_staging_16);
   plan->local_bytes = hk_g18_plan_max(plan->local_bytes, launch->local_bytes);
   plan->imageblock_stride = hk_g18_plan_max(plan->imageblock_stride,
                                             launch->imageblock_stride);
   plan->variable_shared_bytes = hk_g18_plan_max(
      plan->variable_shared_bytes, launch->variable_shared_bytes);
}

#endif
