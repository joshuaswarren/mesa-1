# Copyright 2019 Broadcom
# SPDX-License-Identifier: MIT

libasahi_noop_drm_shim = shared_library(
  'asahi_noop_drm_shim',
  'asahi_noop.c',
  include_directories: [inc_include, inc_src],
  dependencies: [dep_drm_shim, dep_valgrind],
  gnu_symbol_visibility : 'hidden',
  install : true,
)

if with_tests
  test(
    'asahi_noop_get_params_size',
    executable(
      'asahi_noop_get_params_size_test',
      files('get_params_size_test.c'),
      c_args : [c_msvc_compat_args, no_override_init_args],
      gnu_symbol_visibility : 'hidden',
      include_directories : [inc_include, inc_src],
      dependencies : [dep_drm_shim, dep_valgrind],
    ),
    suite : ['asahi'],
  )
endif
