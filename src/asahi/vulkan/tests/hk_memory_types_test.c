/*
 * Copyright 2026 Joshua Warren
 * SPDX-License-Identifier: MIT
 *
 * Unit test for the cached-DEVICE_LOCAL memory type guards:
 * the virtio probe veto in hk_cached_binds_probeable() and the
 * external-buffer type mask in hk_external_buffer_type_bits().
 */

#include <assert.h>
#include <stdint.h>
#include <string.h>

#include "hk_physical_device.h"

int
main(void)
{
   /* The cached-bind capability probe is meaningful only where
    * agx_bo_bind returns the kernel's verdict; on virtio it returns the
    * enqueue result, so the type must not be probed (and is disabled). */
   struct agx_device dev = {0};
   assert(hk_cached_binds_probeable(&dev));
   dev.is_virtio = true;
   assert(!hk_cached_binds_probeable(&dev));

   /* Buffers created with external handle types must not see the
    * cached type: it refuses export at allocate time. */
   struct hk_physical_device pdev = {0};
   pdev.mem_type_count = 3;
   pdev.cached_weights_type = 2;
   assert(hk_external_buffer_type_bits(&pdev, 0x7) == 0x3);
   assert(hk_external_buffer_type_bits(&pdev, 0x0) == 0x0);

   /* When the kernel refused the flag there is no cached type to mask
    * (the UINT8_MAX sentinel must not shift out of range). */
   pdev.cached_weights_type = UINT8_MAX;
   assert(hk_external_buffer_type_bits(&pdev, 0x7) == 0x7);

   return 0;
}
