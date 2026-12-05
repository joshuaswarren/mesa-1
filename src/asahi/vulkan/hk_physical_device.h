/*
 * Copyright 2024 Valve Corporation
 * Copyright 2024 Alyssa Rosenzweig
 * Copyright 2022-2023 Collabora Ltd. and Red Hat Inc.
 * SPDX-License-Identifier: MIT
 */

#pragma once

#include "asahi/lib/agx_device.h"
#include <sys/types.h>
#include "hk_private.h"
#include "vk_physical_device.h"
#include "vk_sync.h"
#include "wsi_common.h"

struct hk_instance;
struct hk_physical_device;

struct hk_queue_family {
   VkQueueFlags queue_flags;
   uint32_t queue_count;
};

struct hk_memory_heap {
   uint64_t size;
   uint64_t used;
   VkMemoryHeapFlags flags;
};

struct hk_physical_device {
   struct vk_physical_device vk;
   dev_t render_dev;
   int master_fd;

   /* Only used for VK_EXT_memory_budget */
   struct agx_device dev;

   struct wsi_device wsi_device;

   uint8_t device_uuid[VK_UUID_SIZE];

   // TODO: add mapable VRAM heap if possible
   struct hk_memory_heap mem_heaps[3];
   VkMemoryType mem_types[3];
   uint8_t mem_heap_count;
   uint8_t mem_type_count;

   /* Index into mem_types of the pure DEVICE_LOCAL type whose BOs bind with
    * DRM_ASAHI_BIND_CACHED, or UINT8_MAX when the kernel refuses the flag. */
   uint8_t cached_weights_type;
   uint64_t sysmem;

   struct hk_queue_family queue_families[3];
   uint8_t queue_family_count;

   struct vk_sync_type syncobj_sync_type;
   const struct vk_sync_type *sync_types[2];

   simple_mtx_t debug_compile_lock;
};

VK_DEFINE_HANDLE_CASTS(hk_physical_device, vk.base, VkPhysicalDevice,
                       VK_OBJECT_TYPE_PHYSICAL_DEVICE)

/* Whether a cached-bind capability probe can run on this device. On
 * virtio, agx_bo_bind only queues the bind request and returns the
 * enqueue result, not the host kernel's verdict — the probe would
 * advertise the cached type even when the host refuses
 * DRM_ASAHI_BIND_CACHED, and agx_virtio_bo_alloc does not propagate
 * AGX_BO_CACHED anyway. */
static inline bool
hk_cached_binds_probeable(const struct agx_device *dev)
{
   return !dev->is_virtio;
}

/* memoryTypeBits for a buffer created with external handle types: drop
 * the cached DEVICE_LOCAL type, which refuses external handles at
 * allocate time and would send device-local-first allocators to
 * VK_ERROR_INVALID_EXTERNAL_HANDLE on a legal path. */
static inline uint32_t
hk_external_buffer_type_bits(const struct hk_physical_device *pdev,
                             uint32_t type_bits)
{
   if (pdev->cached_weights_type != UINT8_MAX)
      type_bits &= ~(1u << pdev->cached_weights_type);
   return type_bits;
}

static inline struct hk_instance *
hk_physical_device_instance(struct hk_physical_device *pdev)
{
   return (struct hk_instance *)pdev->vk.instance;
}

VkResult hk_create_drm_physical_device(struct vk_instance *vk_instance,
                                       struct _drmDevice *drm_device,
                                       struct vk_physical_device **pdev_out);

void hk_physical_device_destroy(struct vk_physical_device *vk_device);

#if defined(VK_USE_PLATFORM_WAYLAND_KHR) ||                                    \
   defined(VK_USE_PLATFORM_XCB_KHR) || defined(VK_USE_PLATFORM_XLIB_KHR) ||    \
   defined(VK_USE_PLATFORM_DISPLAY_KHR)
#define HK_USE_WSI_PLATFORM
#endif
