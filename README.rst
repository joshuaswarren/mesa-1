`Mesa <https://mesa3d.org>`_ - The 3D Graphics Library
======================================================


The projects
------------

Part of the Omarchy on Apple Silicon ecosystem:

- `omarchy-mlx <https://github.com/joshuaswarren/omarchy-mlx>`_ — MLX on the Apple GPU under Linux, and Core ML models on the Neural Engine.
- `omarchy-ane <https://github.com/joshuaswarren/omarchy-ane>`_ — Linux driver for the Apple Neural Engine: DRM kernel modules and libane.
- `mil-hwx-compiler <https://github.com/joshuaswarren/mil-hwx-compiler>`_ — compiles Core ML MIL into ANE programs on Linux (M1/M2 targets).
- `metal2vk <https://github.com/joshuaswarren/metal2vk>`_ — translates Metal compute kernels to Vulkan SPIR-V with open tools.
- `omarchy-cluster <https://github.com/joshuaswarren/omarchy-cluster>`_ — one local model split across Macs on macOS and Omarchy Linux.
- `omarchy-apple-dev <https://github.com/joshuaswarren/omarchy-apple-dev>`_ — build and ship iOS apps from Omarchy Linux, no Xcode or Mac.
- `omarchy-egpu <https://github.com/joshuaswarren/omarchy-egpu>`_ — eGPU setup, diagnostics and measured local-inference results on Omarchy Linux.
- `ane-linux-experiments <https://github.com/joshuaswarren/ane-linux-experiments>`_ — Neural Engine on Linux: verified primitives, receipt-backed macOS parity.
- `coreglass <https://github.com/joshuaswarren/coreglass>`_ — profiler that shows where local inference loses speed on Apple Silicon Linux.
- `omarchy-inference-fleet <https://github.com/joshuaswarren/omarchy-inference-fleet>`_ — reproducible, pinned single-node MLX inference baselines.
- `remnic <https://github.com/joshuaswarren/remnic>`_ — local-first memory and context for AI agents.
- Platform upstream: `omarchy-mac <https://github.com/omacom/omarchy-mac>`_ — Omarchy on Apple Silicon Macs.

Measured driver results
-----------------------

omarchy-mlx builds its Vulkan driver from this fork at ``53ad9af196f5``
(the merge of #20 on branch ``w7b/hk-lineage-hoist-bf16``), recorded in
`packaging/qualified-mesa-commit
<https://github.com/joshuaswarren/omarchy-mlx/blob/main/packaging/qualified-mesa-commit>`_.
Linux against macOS on the same Macs with this driver is in the `omarchy-mlx
parity card <https://github.com/joshuaswarren/omarchy-mlx#how-close-to-macos>`_.

Each row below is a decode A/B from the pull request that made the change.
Both arms ran on the same Mac with identical greedy output. Before is the
driver the pull request compared against. Change is After over Before.

.. list-table::
   :header-rows: 1

   * - Pull request (merge commit)
     - In the ``53ad9af196f5`` pin
     - Mac
     - Model, context
     - Before, tok/s
     - After, tok/s
     - Change
   * - `#15 <https://github.com/joshuaswarren/mesa-1/pull/15>`_ (``f6ffdc2b4a6f``)
     - yes
     - 16-inch M1 Max MacBook Pro
     - Qwen3-4B-Instruct-2507 4-bit, 512
     - 99.228 (``1650fc1a33``)
     - 102.617
     - +3.42%
   * - `#15 <https://github.com/joshuaswarren/mesa-1/pull/15>`_ (``f6ffdc2b4a6f``)
     - yes
     - 16-inch M1 Max MacBook Pro
     - Qwen3-4B-Instruct-2507 4-bit, 2048
     - 89.817 (``1650fc1a33``)
     - 92.827
     - +3.35%
   * - `#16 <https://github.com/joshuaswarren/mesa-1/pull/16>`_ (``c9247802eabf``)
     - yes
     - 14-inch M2 Max MacBook Pro
     - Qwen3.8-2B 4-bit, 512
     - 191.33 (``1650fc1a33``)
     - 202.60
     - +5.89%
   * - `#16 <https://github.com/joshuaswarren/mesa-1/pull/16>`_ (``c9247802eabf``)
     - yes
     - 14-inch M2 Max MacBook Pro
     - Qwen3.8-2B 4-bit, 2048
     - 187.65 (``1650fc1a33``)
     - 198.77
     - +5.93%
   * - `#16 <https://github.com/joshuaswarren/mesa-1/pull/16>`_ (``c9247802eabf``)
     - yes
     - 14-inch M2 Max MacBook Pro
     - Qwen3.5-9B, 512
     - 62.35 (``1650fc1a33``)
     - 63.86
     - +2.42%
   * - `#16 <https://github.com/joshuaswarren/mesa-1/pull/16>`_ (``c9247802eabf``)
     - yes
     - 14-inch M2 Max MacBook Pro
     - Qwen3.5-9B, 2048
     - 61.26 (``1650fc1a33``)
     - 62.74
     - +2.42%
   * - `#20 <https://github.com/joshuaswarren/mesa-1/pull/20>`_ (``53ad9af196f5``)
     - yes
     - 14-inch M2 Max MacBook Pro
     - Qwen3.8-2B 4-bit, 512
     - 210.36 (#18, ``4e7b50b45c7d``)
     - 211.52
     - +0.55%
   * - `#21 <https://github.com/joshuaswarren/mesa-1/pull/21>`_ (``af49eb266b17``)
     - no, newer
     - 16-inch M1 Max MacBook Pro
     - Qwen3-4B-Instruct-2507 4-bit, 512
     - 104.50 (#19 defaults)
     - 105.14
     - +0.61%
   * - `#21 <https://github.com/joshuaswarren/mesa-1/pull/21>`_ (``af49eb266b17``)
     - no, newer
     - 16-inch M1 Max MacBook Pro
     - Qwen3-4B-Instruct-2507 4-bit, 2048
     - 94.10 (#19 defaults)
     - 94.77
     - +0.71%

The rows are not additive across pull requests: each one ran on the
omarchy-mlx build and kernel of its day. #22 (``c7edee242e2c``, also newer
than the pin) turned on ``HK_FAST_SUBMIT`` by default. Its A/B, measured in
#13, cut the driver's userspace CPU time per token by 45.8% on the 16-inch
M1 Max MacBook Pro and by 55.8% on the 13-inch M1 MacBook Pro. Median decode
time per token went from 9.580 to 9.557 ms and from 22.615 to 22.572 ms,
with identical greedy output.

Source
------

This repository lives at https://gitlab.freedesktop.org/mesa/mesa.
Other repositories are likely forks, and code found there is not supported.


Build & install
---------------

You can find more information in our documentation (`docs/install.rst
<https://docs.mesa3d.org/install.html>`_), but the recommended way is to use
Meson (`docs/meson.rst <https://docs.mesa3d.org/meson.html>`_):

.. code-block:: sh

  $ meson setup build
  $ ninja -C build/
  $ sudo ninja -C build/ install

Support
-------

Many Mesa devs hang on IRC; if you're not sure which channel is
appropriate, you should ask your question on `OFTC's #dri-devel
<irc://irc.oftc.net/dri-devel>`_, someone will redirect you if
necessary.
Remember that not everyone is in the same timezone as you, so it might
take a while before someone qualified sees your question.
To figure out who you're talking to, or which nick to ping for your
question, check out `Who's Who on IRC
<https://dri.freedesktop.org/wiki/WhosWho/>`_.

The next best option is to ask your question in an email to the
mailing lists: `mesa-dev\@lists.freedesktop.org
<https://lists.freedesktop.org/mailman/listinfo/mesa-dev>`_


Bug reports
-----------

If you think something isn't working properly, please file a bug report
(`docs/bugs.rst <https://docs.mesa3d.org/bugs.html>`_).


Contributing
------------

Contributions are welcome, and step-by-step instructions can be found in our
documentation (`docs/submittingpatches.rst
<https://docs.mesa3d.org/submittingpatches.html>`_).

Note that Mesa uses gitlab for patches submission, review and discussions.
