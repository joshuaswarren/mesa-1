/* SPDX-License-Identifier: MIT */
#undef NDEBUG
#include <assert.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>

#include "aurora/lib/agx_bo.h"
#include "hk_device.h"
#include "hk_entrypoints.h"
#include "hk_instance.h"
#include "hk_physical_device.h"

/* Keep one reference so the real unreference path needs no DRM device. */
static struct agx_bo shared_bo = {
   .flags = AGX_BO_SHARED | AGX_BO_SHAREABLE,
   .refcnt = 1,
};

__typeof__(agx_bo_import) __wrap_agx_bo_import;

struct agx_bo *
__wrap_agx_bo_import(struct agx_device *dev, int fd)
{
   agx_bo_reference(&shared_bo);
   return &shared_bo;
}

static void
test_memory_types(const char *app, const char *engine, bool expect_dev_local,
                  uint32_t expect_vendor, bool cached)
{
   struct hk_instance instance = {0};
   struct hk_physical_device pdev = {0};
   struct hk_device dev = {0};
   pdev.vk.instance = &instance.vk;
   dev.vk.physical = &pdev.vk;
   vk_object_base_init(&dev.vk, &dev.vk.base, VK_OBJECT_TYPE_DEVICE);

   const driConfigFileParseParams params = {
      .driverName = "hk",
      .applicationName = app,
      .engineName = engine,
   };
   hk_parse_dri_options(&instance.drirc, &params);
   assert(instance.drirc.debug.force_vk_vendor == expect_vendor);

   /* A kernel advertising DRM_ASAHI_BIND_CACHED registers the pure
    * DEVICE_LOCAL type ahead of the host-visible supersets. */
   if (cached) {
      pdev.has_cached_weights_type = true;
      pdev.cached_weights_type = 0;
      pdev.mem_types[pdev.mem_type_count++] = (VkMemoryType){
         .propertyFlags = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT,
         .heapIndex = 0,
      };
   }

   hk_init_memory_types(&pdev, 0);
   assert(pdev.mem_type_count == (expect_dev_local || cached ? 3 : 2));
   /* An overflow past mem_types[3] would have clobbered these. */
   assert(pdev.has_cached_weights_type == cached);
   assert(pdev.mem_heap_count == 0);
   const VkMemoryPropertyFlags uma = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT |
                                     VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT |
                                     VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
   const unsigned base = cached ? 1 : 0;
   if (cached)
      assert(pdev.mem_types[0].propertyFlags ==
             VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
   assert(pdev.mem_types[base + 0].propertyFlags ==
          (uma | VK_MEMORY_PROPERTY_HOST_CACHED_BIT));
   assert(pdev.mem_types[base + 1].propertyFlags == uma);
   if (expect_dev_local && !cached)
      assert(pdev.mem_types[base + 2].propertyFlags ==
             VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
   for (unsigned i = 0; i < pdev.mem_type_count; i++)
      assert(pdev.mem_types[i].heapIndex == 0);

   VkMemoryFdPropertiesKHR props = {
      .sType = VK_STRUCTURE_TYPE_MEMORY_FD_PROPERTIES_KHR,
   };
   assert(hk_GetMemoryFdPropertiesKHR(
             hk_device_to_handle(&dev),
             VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT, 42,
             &props) == VK_SUCCESS);
   assert(props.memoryTypeBits ==
          (BITFIELD_MASK(pdev.mem_type_count) &
           ~(cached ? BITFIELD_BIT(pdev.cached_weights_type) : 0)));
   assert(shared_bo.refcnt == 1);

   driDestroyOptionCache(&instance.drirc.options);
   driDestroyOptionInfo(&instance.drirc.available_options);
   vk_object_base_finish(&dev.vk.base);
}

int
main(void)
{
   /* Verify the executable="RDR2.exe" split in a fresh process before
    * xmlconfig caches execname for the parent test binary. */
   pid_t pid = fork();
   assert(pid >= 0);
   if (pid == 0) {
      assert(setenv("MESA_DRICONF_EXECUTABLE_OVERRIDE", "RDR2.exe", 1) == 0);
      test_memory_types(NULL, NULL, false, 0x106b, false);
      test_memory_types("RDR2.exe", "vkd3d", false, 0x106b, false);
      test_memory_types("Red Dead Redemption 2", "SGA", true, 0x106b, false);
      test_memory_types("Red Dead Redemption 2", "SGA", true, 0x106b, true);
      _exit(0);
   }
   int status = 0;
   assert(waitpid(pid, &status, 0) == pid);
   assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);

   test_memory_types("Other game", "vkd3d-proton", false, 0, false);
   test_memory_types("Test Red Dead Redemption 2", "SGA", false, 0, false);
   test_memory_types("Red Dead Redemption 2 Demo", "SGA", false, 0, false);
   test_memory_types("Red Dead Redemption 2", "SGA", true, 0, false);
   /* With the cached DEVICE_LOCAL type present the drirc option must not
    * append a flag-identical copy: mem_types[3] would overflow and the
    * strict subset would sit after its supersets. */
   test_memory_types("Other game", "vkd3d-proton", false, 0, true);
   test_memory_types("Red Dead Redemption 2", "SGA", true, 0, true);
   return 0;
}
