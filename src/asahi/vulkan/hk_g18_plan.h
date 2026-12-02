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

/* What one launch's shader declares, in compiler units (local and scratch
 * footprints in bytes, registers and staging in halfwords). */
struct hk_g18_launch_footprint {
   uint32_t gprs;
   bool staging_known;
   uint32_t staging_halfs;
   uint32_t imageblock_stride;
   uint32_t local_bytes;
   uint32_t scratch_bytes;
   uint32_t spectpr_scratch_bytes;
   bool has_preamble;
   uint32_t preamble_gprs;
   uint32_t preamble_scratch_bytes;
   uint32_t preamble_staging_halfs;
   bool preamble_staging_known;
   uint32_t local_size[3];
};

/* Version 1 reads local_bytes in 4-byte elements: raw bytes are
 * admission-rejected EINVAL "invalid resource metadata" (#55 probes). The
 * kernel accepts bit1 (constant program) only with bit2 (its staging known),
 * so a preamble whose staging is unknown stays refused rather than claimed. */
static inline struct drm_asahi_g18_compute_resources
hk_g18_plan_launch(const struct hk_g18_launch_footprint *f)
{
   const bool pre = f->has_preamble;
   return (struct drm_asahi_g18_compute_resources){
      .version = 1,
      .flags = (f->staging_known ? 1u : 0u) | (pre ? 2u : 0u) |
               (pre && f->preamble_staging_known ? 4u : 0u),
      .registers_16 = f->gprs,
      .scratch_bytes = f->scratch_bytes,
      .spectpr_scratch_bytes = f->spectpr_scratch_bytes,
      .staging_16 = f->staging_halfs,
      .constant_registers_16 = pre ? f->preamble_gprs : 0,
      .constant_scratch_bytes = pre ? f->preamble_scratch_bytes : 0,
      .constant_staging_16 = pre ? f->preamble_staging_halfs : 0,
      .local_bytes = f->local_bytes / 4,
      .imageblock_stride = f->imageblock_stride,
      .local_size = {f->local_size[0], f->local_size[1], f->local_size[2]},
   };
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
