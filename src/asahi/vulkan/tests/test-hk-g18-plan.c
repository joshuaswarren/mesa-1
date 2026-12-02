/* Consumer-visible check of the G18 compute plan a batched stream sends.
 * cc -I../../../../include -I../../../../include/drm-uapi -I.. \
 *    test-hk-g18-plan.c && ./a.out */
#include <stdio.h>

#include "hk_g18_plan.h"

static int failures;

#define CHECK(cond, ...)                                                       \
   do {                                                                        \
      if (!(cond)) {                                                           \
         failures++;                                                           \
         printf("FAIL line %d: ", __LINE__);                                   \
         printf(__VA_ARGS__);                                                  \
         printf("\n");                                                         \
      }                                                                        \
   } while (0)

static struct drm_asahi_g18_compute_resources
launch(uint32_t regs, uint32_t staging, uint32_t x, uint32_t y, uint32_t z)
{
   return (struct drm_asahi_g18_compute_resources){
      .version = 1,
      .flags = 1,
      .registers_16 = regs,
      .staging_16 = staging,
      .local_size = {x, y, z},
   };
}

int
main(void)
{
   struct drm_asahi_g18_compute_resources plan = {0};

   /* The job 131 shape: big user launches, then a small precompiled helper
    * (vkCmdFillBuffer) joins the open stream and seals it. The stream's
    * plan must still cover the 1024-thread, 96-register launches. */
   struct drm_asahi_g18_compute_resources big = launch(96, 40, 1024, 1, 1);
   struct drm_asahi_g18_compute_resources helper = launch(8, 4, 32, 1, 1);
   helper.scratch_bytes = 64;
   hk_g18_plan_merge(&plan, true, &big);
   hk_g18_plan_merge(&plan, false, &big);
   hk_g18_plan_merge(&plan, false, &helper);
   CHECK(plan.registers_16 == 96, "registers shrank to %u", plan.registers_16);
   CHECK(plan.staging_16 == 40, "staging shrank to %u", plan.staging_16);
   CHECK(plan.local_size[0] == 1024 && plan.local_size[1] == 1 &&
            plan.local_size[2] == 1,
         "local dims %ux%ux%u, want 1024x1x1", plan.local_size[0],
         plan.local_size[1], plan.local_size[2]);
   CHECK(plan.scratch_bytes == 64, "helper scratch lost: %u",
         plan.scratch_bytes);

   /* Local dims come whole from the largest-product launch, never a
    * per-axis max that could exceed 1024 threads. */
   struct drm_asahi_g18_compute_resources wide = launch(8, 4, 512, 2, 1);
   struct drm_asahi_g18_compute_resources tall = launch(8, 4, 1, 1, 64);
   hk_g18_plan_merge(&plan, true, &wide);
   hk_g18_plan_merge(&plan, false, &tall);
   CHECK(plan.local_size[0] == 512 && plan.local_size[1] == 2 &&
            plan.local_size[2] == 1,
         "local dims %ux%ux%u, want 512x2x1", plan.local_size[0],
         plan.local_size[1], plan.local_size[2]);

   /* The first launch of a stream replaces whatever the stream held. */
   struct drm_asahi_g18_compute_resources small = launch(4, 2, 8, 1, 1);
   hk_g18_plan_merge(&plan, true, &small);
   CHECK(plan.registers_16 == 4 && plan.local_size[0] == 8,
         "first launch kept stale plan: regs %u x %u", plan.registers_16,
         plan.local_size[0]);

   /* Staging known (bit0) holds only if every launch knows its staging. A
    * constant program (bit1) needs bit2 in the kernel, so both survive. */
   struct drm_asahi_g18_compute_resources constant = launch(4, 2, 8, 1, 1);
   constant.flags = 6;
   hk_g18_plan_merge(&plan, false, &constant);
   CHECK(plan.flags == 6, "flags 0x%x, want 0x6", plan.flags);

   /* Unknown local geometry (bit3) requires zero dims. */
   struct drm_asahi_g18_compute_resources geometry = launch(4, 2, 0, 0, 0);
   geometry.flags = 9;
   hk_g18_plan_merge(&plan, true, &small);
   hk_g18_plan_merge(&plan, false, &geometry);
   CHECK(plan.flags == 9 && plan.local_size[0] == 0 &&
            plan.local_size[1] == 0 && plan.local_size[2] == 0,
         "flags 0x%x dims %ux%ux%u, want 0x9 and 0x0x0", plan.flags,
         plan.local_size[0], plan.local_size[1], plan.local_size[2]);

   if (failures)
      printf("%d failure(s)\n", failures);
   else
      printf("PASS\n");
   return failures != 0;
}
