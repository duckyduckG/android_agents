---
name: mainline-requirements
description: >-
  Vendor-agnostic mainline Linux engineering standards for mobile and embedded
  device bringup, grounded in upstream kernel documentation. Covers
  upstream-first subsystem reuse, Devicetree schema and ABI compliance,
  modern driver idioms (devres/regmap/gpiod/PM), hardware safety verification,
  clean Linux userspace separation, linear git/patch hygiene, and mandatory
  verification with private log handling. Use when working on mainline Linux
  kernels, Device Trees, DT bindings, initramfs, firmware, userspace hardware
  daemons, or mobile Linux rootfs builds on any SoC or board.
---

# Mainline Linux Requirements for Device Bringup

Vendor-agnostic engineering standards for bringing up and maintaining mainline
Linux on mobile and embedded hardware, aligned with upstream Linux kernel
documentation:
- `Documentation/process/submitting-patches.rst`
- `Documentation/process/coding-style.rst`
- `Documentation/devicetree/bindings/submitting-patches.rst`
- `Documentation/devicetree/bindings/writing-schema.rst`
- `Documentation/devicetree/bindings/ABI.rst`
- `Documentation/driver-api/driver-model/devres.rst`
- `Documentation/ABI/README`

---

## 1. Upstream-First Subsystem Reuse & Hardware Block Triage

**Reuse standard Linux kernel subsystems before writing or porting code.**
Never import a downstream vendor, BSP, or Android kernel driver when an
upstream subsystem exists or can be cleanly extended:

| Hardware Domain | Standard Mainline Linux Subsystem | Avoid |
| --- | --- | --- |
| Display / GPU | DRM/KMS (`drm_panel`, `drm_bridge`, atomic modesetting) + Mesa (Gallium/Vulkan) | Downstream framebuffer/display stacks, proprietary GPU kernel modules |
| Video Encode/Decode | V4L2 M2M stateless/stateful codecs | Vendor media/codec char drivers |
| Camera / ISP / JPEG / Flash | V4L2 + Media Controller + V4L2 M2M (`v4l2jpegenc`/scaler) + `v4l2-async` + `v4l2-cci` + `leds-class-flash` (`CONFIG_V4L2_FLASH_LED_CLASS`) | Downstream camera stacks, custom ioctl blobs |
| Touchscreen / Keys / Haptics | `input` subsystem (`drm_panel_follower`, `device_may_wakeup()`, `KEY_WAKEUP`, `FF_RUMBLE`/input-ff) | Vendor procfs/sysfs toggles, `FB_EVENT_BLANK` hooks |
| Audio | ALSA / ASoC (`simple-audio-card` / machine drivers) + ALSA UCM2 + PipeWire | Out-of-tree vendor audio stacks |
| Sensors | IIO (`mount-matrix`, triggered buffers) + `iio-sensor-proxy` | Custom sensor HAL char devices |
| Power / Battery / USB-C | `power_supply`, `usb/typec/tcpm`, `usb-role-switch`, `regulator`, `thermal` | Downstream `extcon` hacks, proprietary charger state machines |
| Connectivity | `cfg80211`/`mac80211`, `bluetooth` (HCI), `net/nfc` (`PF_NFC`/`NCI`), `net/wwan`, `drivers/gnss`, `remoteproc` | Vendor out-of-tree wireless/NFC char wrappers |

### Audit Missing SoC Hardware Blocks Before Chasing Software Workarounds
When a subsystem is slow or missing features (e.g., slow CPU JPEG encoding,
missing camera post-processing, missing HW codec), **audit the SoC's actual
hardware blocks first** in the downstream SoC DTSI and mainline clock/power
drivers (`drivers/clk/`, `drivers/pmdomain/`, `drivers/iommu/`) before tuning
software fallbacks indefinitely.

Classify every missing hardware block into two tiers to choose bringup order:
- **Tier 1 — Stateless / Firmware-Free Accelerators (Bring Up First):**
  Blocks with register-driven hardware pipelines, existing mainline clocks,
  GDSCs/power-domains, and SMMU/IOMMU IDs, and **no proprietary firmware blob**
  (for example, a dedicated hardware JPEG encoder like `qcom-jpeg` exposed as a
  standard V4L2 M2M `NV12 -> JPEG` device). These are straightforward to write,
  easy to validate with `v4l2-compliance`, and deliver immediate performance
  and power wins.
- **Tier 2 — Stateful / Firmware-Dependent Blocks (Bring Up Later):**
  Blocks that require loading proprietary MCU/DSP firmware blobs and driving
  undocumented microcode command queues (for example, a camera post-processor
  like `qcom-cpp` needing `cpp_firmware_v*.fw` and custom stripe/command
  packets). Document their MMIO regions, clocks, GDSCs, and firmware needs,
  keep software/GPU fallbacks solid first, and tackle them only after Tier 1
  blocks and baseline benchmarks are complete.

### Modern Kernel Driver Idioms & Zero Kernel Hardcoding
When writing or extending a mainline driver:
- **Never hardcode board calibration or vendor policy in the kernel:** Do not
  embed device-specific ACDB/gain tables, sensor tuning constants, or OEM
  quirks inside a generic mainline driver. Keep kernel drivers SoC-generic so
  any other board using the same SoC can reuse them unchanged. Expose standard
  controls (ALSA kcontrols, V4L2 controls, IIO attributes, or DT properties for
  physical hardware limits) and let userspace (ALSA UCM2, libcamera YAML tuning
  files, udev, daemons) supply device calibration and runtime policy.
- **Keep driver changes non-invasive and opt-in:** Never alter upstream driver
  behavior unconditionally for one board's quirk. Gate board-specific behavior
  behind standard DT properties, compatible strings, or opt-in subsystem
  controls so unaffected devices retain exact upstream behavior.
- **Managed resources (`devres.rst`):** Prefer `devm_*` APIs (`devm_kzalloc`,
  `devm_ioremap_resource`, `devm_clk_get_optional`, `devm_regulator_get`,
  `devm_gpiod_get_optional`, `devm_request_threaded_irq`, `devm_add_action_or_reset`)
  so probe error paths and remove paths cannot leak resources.
- **Deferred probe & diagnostics:** Use `dev_err_probe()` for probe-time
  errors that may return `-EPROBE_DEFER`.
- **Abstractions & locking:** Use `regmap`, `gpiod` (never legacy integer
  `gpio_*`), `clk_bulk`/`regulator_bulk`, and scoped `guard(mutex)` where
  appropriate.
- **Power management & independent subdev rails:** Implement runtime PM /
  system sleep cleanly so unused peripherals (NFC, cameras, codecs, GNSS) draw
  zero idle power. On mainline Linux, companion I2C/CCI subdevs (VCM lens
  actuators, EEPROMs, flash controllers) can be opened independently by `udev`,
  PipeWire/WirePlumber, or `v4l2-ctl` while the main sensor is
  runtime-suspended — never rely on a companion sensor to hold shared I/O
  pull-up rails up. Declare and manage each subdev's own I/O pull-up supply
  (`vio-supply`) alongside its core power rail (`vdd-supply`), verified against
  the board's downstream DTSI.
- **Userspace daemon IPC, cancellation & suspend handshakes:** When writing or
  modifying hardware daemons/workers (fingerprint, modem, NFC, audio) over Unix
  sockets or pipes, always verify non-happy-path lifecycles:
  - Half-close cancellation (`shutdown(fd, SHUT_WR)`) triggers `POLLIN |
    POLLRDHUP` (not `POLLHUP`) on Linux; polling with `events = 0` will miss
    cancel EOFs and wedge single-threaded servers.
  - Handle suspend/resume protocol handshakes cleanly and reset hardware state
    before returning to the accept loop.
- **Async callback & threading contracts:** Before connecting callbacks across
  threads (e.g., `libcamera::Signal` + `libcamera::Object` on a Qt/worker
  thread, or V4L2/GStreamer bus callbacks), verify thread-affinity delivery
  semantics in the library header so a blocked caller cannot deadlock waiting
  on a queued callback, and always queue enough DMA buffers (`>= 2` for
  ping-pong VFE/M2M pipelines) to start streaming.
- **Standard ABI only (`Documentation/ABI/README`):** Never add ad-hoc
  `/proc` entries, custom `/sys` knobs, or vendor ioctls when a standard
  subsystem interface already exists. Drop all Android-only hooks and
  boilerplate.

---

## 2. Devicetree & Binding Schema Compliance

Per `Documentation/devicetree/bindings/submitting-patches.rst`,
`writing-schema.rst`, and `ABI.rst`:

- **Hardware description only:** Devicetree describes physical hardware
  topology, never OS policy, userspace configuration, or Android-only virtual
  nodes.
- **Patch separation and ordering (mandatory for bisectability):**
  1. **Binding patch first:** `dt-bindings: <dir>: ...` (or `<subsys>: dt-bindings: ...`
     for subsystems that expect reverse prefix order such as `ASoC`, `media`,
     `regulator`, `spi`, `scsi`, `ufs`). Do not write "Documentation", "doc",
     "YAML", or "binding" redundantly in the subject.
  2. **Driver patch(es) second:** Code implementing the binding.
  3. **Board/SoC DTS patch(es) last:** Placed at the end of the series so
     drivers never depend on DTS and SoC trees can merge DTS independently.
- **Schema rules & validation:**
  - Every `compatible` string and property used in a DTS must be documented in
    `Documentation/devicetree/bindings/**/*.yaml` first.
  - Dual-license new YAML schemas:
    `SPDX-License-Identifier: (GPL-2.0-only OR BSD-2-Clause)`.
  - List properties before child subnodes; use standard unit suffixes
    (`-microvolt`, `-microamp`, `-millivolt`, `-us`, `-ms`, `-hz`) and standard
    GPIO/IRQ flags (`GPIO_ACTIVE_HIGH/LOW`, `IRQ_TYPE_*`).
  - Pin storage aliases (e.g. `mmc0` / `mmc1`) so internal storage and
    removable media indices never swap across boots.
  - **Zero `dtc` warnings** on every build; validate modified schemas with
    `make dt_binding_check` and board DTs with `make dtbs_check` when
    available.
  - **Never break existing DT ABI:** New properties added to existing bindings
    must be optional with safe defaults for older DTBs.

### Hardware Safety Verification (Mandatory — Fail-Closed Hard Stop Gate)
Hardware electrical mistakes (overvolting a programmable PMIC rail, exceeding
flash/WLED/charger/haptic current caps, inverting an active-low enable/reset
GPIO, or misconfiguring OVP/thermal limits) can **permanently damage or kill
physical hardware**. LLMs default to plausible training priors (e.g. inventing
`3.3 V` for a `2.8 V` rail) unless constrained by a fail-closed extraction
protocol. Enforce these four mandatory steps on *every* electrical/power edit:

1. **Zero Parametric Memory for Electrical Numbers (Strict Grounding):**
   Never rely on training memory, "typical" voltages, or another board's DTS
   for *any* voltage (`regulator-min/max-microvolt`), current (`*-microamp`),
   OVP/battery/charger limit, flash/torch/WLED/haptic limit, GPIO number,
   polarity (`GPIO_ACTIVE_HIGH/LOW`), pull bias (`bias-pull-*`), power-up/reset
   delay (`startup-delay-us`, `*-delay-ms`), clock rate, or thermal trip.
2. **Quote-Before-Edit (Mandatory Verbatim Extraction):**
   Before calling `edit_file` or `write_file` on any DTS or driver that sets
   an electrical parameter, first extract the **exact verbatim line(s)** and
   `file:line` citation from the target board's downstream DTS/DTSI, downstream
   driver, schematic, or offline vendor binary/log, and copy numeric values
   character-for-character:
   - **Programmable rails (LDO/SMPS/BOB/charger/WLED/flash/haptics/amps):**
     Enforce `proposed_max <= downstream_max` as an absolute invariant — never
     raise any voltage or current cap above the verified target-board ceiling.
   - **Fixed GPIO-switched rails (`regulator-fixed`):** Match downstream
     `min/max-microvolt`, `startup-delay-us`, `regulator-boot-on`/`always-on`,
     and GPIO polarity verbatim so refactors or consumers never misread the rail.
3. **Explicit Abstention (Fail-Closed Stop Contract):**
   If *any* required electrical parameter has no verbatim target-board citation,
   **DO NOT invent, interpolate, or fall back to a default.** Stop immediately
   and report:
   `BLOCKED: unverified hardware parameter <name> — no target-board source found; please confirm exact value before editing/booting.`
4. **Two-Pass Diff & Runtime Verification:**
   - **Pre-boot / pre-commit pass:** Re-audit every numeric electrical constant
     and GPIO/pinctrl flag in `git diff` character-for-character against the
     quoted target-board source before `fastboot boot`, flashing, or commit.
   - **Post-boot runtime check:** After `fastboot boot` on a rail change,
     verify live voltages in `/sys/kernel/debug/regulator/regulator_summary`
     (or `/sys/class/regulator/*/microvolts`) before flashing permanently.
   - **Live-hardware debugfs safety:** Never sweep or bulk-dump SoC
     clock-controller or power-domain `debugfs/regmap/.../registers` files on a
     running device — reading registers inside unclocked or power-collapsed
     domains triggers bus aborts and hard CPU lockups. Inspect only specific
     known-clocked registers or read kernel clock/PM state via `clk_summary` and
     sysfs.

---

## 3. Clean Linux Runtime, Firmware & Profile Separation

- **Zero downstream OS runtime dependencies:** Do not reuse Android ramdisks,
  downstream firmware-loader hacks, or mount vendor Android partitions at
  runtime. Bundle curated standard `/lib/firmware/` directly in the Linux
  rootfs.
- **Userspace problems belong in userspace:** Keep protocol daemons (modem
  control, GNSS, NFC, voice routing, sensor orientation, desktop settings) in
  standard Linux userspace (D-Bus, sockets, systemd, udev, ALSA UCM2,
  GeoClue) rather than kernel workarounds.
- **Strict layer isolation:**
  - Keep shared hardware configs in a common layer, board-specific quirks in a
    device layer, and desktop-environment packages/services strictly inside
    their matching desktop profile so profiles never conflict.
  - **Zero live-only fixes:** Every fix, package, udev rule, service, or config
    verified live on hardware must be mirrored back into repository source so
    clean builds reproduce it automatically.
  - **Pin custom-built packages & rebuild cleanly:** When a rootfs overlays
    self-built or patched packages (Mesa, libcamera, ModemManager, libfprint,
    desktop apps) over distro repositories, explicitly hold/pin them
    (`apt-mark hold` or distro equivalent) in the rootfs build script so
    package upgrades cannot silently replace hardware fixes, and ensure
    `--clean` build orchestrators automatically rebuild any wiped staged
    artifacts before assembling the rootfs.

---

## 4. Patch Hygiene, Terminology & Upstream Readiness

Per `Documentation/process/submitting-patches.rst` and `coding-style.rst`:

- **Atomic, bisectable, linear history:** One logical change per commit (do
  not bundle unrelated subsystems like NFC and camera into one DTS commit); no
  merge commits on device kernel branches. Every commit must compile cleanly.
- **Commit messages:** Subsystem-prefixed subject (`<= 72–80` chars),
  imperative mood, why-then-what body explaining the root cause and fix,
  `Fixes: <12-char-sha> ("<subject>")` when fixing a regression, and
  `Assisted-by: LLM` trailer where applicable.
- **Developer Certificate of Origin (`Signed-off-by:`):** Add `-s` **only on
  commits you authored**. Never add your `Signed-off-by:` when picking or
  applying another author's unmodified patch (`git am` without `-s`).
- **SPDX & copyright headers:** Include valid SPDX license identifiers and
  copyright headers on all newly created source files and scripts.
- **Plain standard Linux terminology:** Use direct, accurate terms in code,
  comments, commit messages, and docs (e.g. "userspace daemon", "mainline
  Linux", "upstream driver"); avoid redundant qualifiers such as "pure",
  "pure-userspace", or "pure mainline".
- **Device-neutral upstream repositories:** In shared/upstream components
  (compositors, apps, Mesa, generic daemons), keep code, APIs, tests, and docs
  completely free of board/OEM names; keep hardware test notes in commit
  messages only.
- **Self-contained docs & synchronized READMEs:** Update matching `README.md`
  and docs in the same commit whenever adding or changing flags, D-Bus APIs,
  config keys, or behavior. Keep TODOs focused on technical requirements
  without third-party repo or out-of-tree audit references.
- **Safe commit mirroring:** When mirroring commits into external push
  repositories, transfer only targeted commits (`git format-patch | git am` or
  `git cherry-pick`) — never overwrite or rsync an entire working tree.

---

## 5. Verification, Testing, Benchmarking & Private Data Hygiene

- **Cross-compile on the host PC, never on the target device:** Build kernels,
  modules, Mesa, libcamera, and userspace binaries on the host using the target
  cross-toolchain and sysroot, then deploy to the device. On-device compilation
  wastes time, battery, and flash wear.
- **Compile & lint before committing:** Zero `dtc` warnings, clean kernel and
  module builds, passing unit tests (`cargo test`, etc.), and passing build /
  script mock tests (`scripts/checkpatch.pl` for upstream kernel patches).
- **Non-destructive hardware testing:** Verify kernel, DT, and initramfs
  changes on real hardware (prefer temporary boot such as `fastboot boot`
  before flashing) and confirm zero regressions in `dmesg` / service logs.
- **Reproduce-first bugfix workflow (Mandatory — never guess fixes):**
  When investigating any hardware, GPU, display, camera, audio, or runtime bug:
  1. **Issue found → Write a minimal reproducer test first** (e.g., an offscreen
     GLES/FBO pixel-readback test, V4L2/GStreamer probe, or unit/script test
     that directly exercises the failing path).
  2. **Replicate the failure objectively** (observe the exact failing value or
     exit code before touching production code).
  3. **Fix the root cause** (never patch around symptoms).
  4. **Re-run the same test to prove the fix passes** and keep the test under
     `tests/` as a permanent regression guard.
- **Verify the exact code path you changed (never proxy-test and mark done):**
  Compiling or running an unrelated CLI tool (e.g., `gst-launch-1.0` when you
  changed an app's `libcamera` capture path, or testing only happy-path unlock
  when you changed a daemon's poll/cancel loop) does NOT prove the change works.
  Exercise the exact new code path end-to-end on hardware (including cancel,
  timeout, suspend/resume, idle-lock vs power-key lock, and error paths) AND
  verify deployed artifact freshness (`sha256sum` / `strings` / `srcversion`)
  before marking any item done.
- **Check caller lifecycle & metadata convergence before blaming drivers:**
  - **Camera mode-switch / `StillCapture`:** Reconfiguring a camera resets
    Software ISP AWB (`ColourGains = (1.0, 1.0)`) and AGC; initial queued
    requests (`0..N-1`) are debayered before frame-0 stats complete. Gate still
    capture on converged metadata (non-unity `ColourGains` + minimum warmup
    frames, with a bounded dark-scene cap) rather than a blind 1–2 frame count.
  - **Intermittent desktop/lockscreen hardware auth:** Inspect `journalctl`
    across both working and failing triggers (e.g. power-key `--immediateLock`
    vs idle-lock `--graceTime`, DPMS off→on wake, non-interactive PAM
    `onFailed` retries) before assuming the kernel driver or worker daemon is
    at fault.
- **Repeatable regression tests & before/after benchmarks (Mandatory):**
  - Every bug fix, driver bringup, or performance change MUST have a repeatable
    test script under `tests/` (or an added check in an existing suite) with
    full stdout/stderr/dmesg captures saved to a gitignored `local/results/`
    directory (falling back to `tests/results/` only for sanitized logs).
  - Before bringing up a hardware accelerator (e.g., hardware JPEG encoder,
    video codec, GPU offload, post-processor) or optimizing a pipeline, capture
    a **repeatable baseline benchmark** (latency in ms, FPS, CPU usage,
    output validity/checksum/color check) on the existing software path, then
    re-run the exact same benchmark after the hardware path lands to prove real
    speedup and zero regressions.
  - Never commit sensitive personal identifiers (IMEI, IMSI, ICCID, serial
    numbers, phone numbers, carrier IPs, personal Wi-Fi SSIDs/passwords, raw
    GPS coordinates) into tracked files or docs.
  - Track broken → fixed → remaining state in a living changelog.
