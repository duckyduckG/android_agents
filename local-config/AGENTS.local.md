# Local AGENTS.md - Portable Skill Router & Token Efficiency

Copy this file as `AGENTS.md` into any repository or working directory, and replace
`<ANDROID_AGENTS_DIR>` with the path to your local clone of `android_agents`
(for example `~/projects/android_agents`).

- **Skills directory:** `<ANDROID_AGENTS_DIR>/skills/`
- **Compact command-output helper:** `<ANDROID_AGENTS_DIR>/skills/usage-improvement/scripts/run_compact.py`
- **Auto-save/reload `/compact` hook:** `<ANDROID_AGENTS_DIR>/skills/usage-improvement/scripts/compact_context_hook.py` (template: `<ANDROID_AGENTS_DIR>/local-config/hooks.example.json`)

## Always-On Rules

1. **Usage improvement (`usage-improvement`)**: Apply in every session.
   Read `<ANDROID_AGENTS_DIR>/skills/usage-improvement/SKILL.md` once per session if not
   already loaded. Search before reading, read targeted line ranges, never re-read
   unchanged files or full caches, batch independent tool calls, and wrap verbose
   commands with `python3 <ANDROID_AGENTS_DIR>/skills/usage-improvement/scripts/run_compact.py -- <cmd>`.
2. **AOSP baseline (`general`)**: Load `<ANDROID_AGENTS_DIR>/skills/general/SKILL.md`
   whenever working inside an AOSP or custom ROM source tree.
3. **On-demand loading**: Match the active task against the table below and open the listed
   `SKILL.md` path directly. Read each needed skill once; do not re-read it in the same session.

## Skill Routing Table

### Always / Cross-Cutting
| Skill | Path | When to use |
| :--- | :--- | :--- |
| `usage-improvement` | `<ANDROID_AGENTS_DIR>/skills/usage-improvement/SKILL.md` | Every session: cut token usage 30-60%+ without quality loss (targeted reads, cache discipline, batching, `run_compact.py`). |
| `mainline-requirements` | `<ANDROID_AGENTS_DIR>/skills/mainline-requirements/SKILL.md` | Mainline Linux mobile bringup: upstream-first drivers, DT schema/binding rules, userspace separation, hardware safety, git hygiene, and mandatory hardware/log verification. |
| `general` | `<ANDROID_AGENTS_DIR>/skills/general/SKILL.md` | Any AOSP / custom ROM / LineageOS / device-tree work: glossary, Android version/QPR ID, repo references, change scope. |
| `code-style` | `<ANDROID_AGENTS_DIR>/skills/code-style/SKILL.md` | Writing, editing, formatting, or reviewing C/C++/Java/Rust, comments, license headers, `Android.bp`, Makefiles, or SELinux policy. |
| `git-commit-style` | `<ANDROID_AGENTS_DIR>/skills/git-commit-style/SKILL.md` | Creating, amending, splitting, or reviewing commits or writing commit messages. |

### Source Tree, Repos & Build System
| Skill | Path | When to use |
| :--- | :--- | :--- |
| `source-tree-structure` | `<ANDROID_AGENTS_DIR>/skills/source-tree-structure/SKILL.md` | Finding where a framework, HAL, sepolicy, init rc, fstab, APEX, mainline module, or overlay lives in AOSP/LineageOS. |
| `repositories-management` | `<ANDROID_AGENTS_DIR>/skills/repositories-management/SKILL.md` | `repo init` / `repo sync`, local manifests, `roomservice`, adding/removing projects, resetting checkouts. |
| `work-behind-internet-firewall` | `<ANDROID_AGENTS_DIR>/skills/work-behind-internet-firewall/SKILL.md` | Blocked/lossy access to googlesource, Gerrit, or GitHub; mirrors, `REPO_URL`, `proxychains`, or `haproxy`. |
| `building-how-to` | `<ANDROID_AGENTS_DIR>/skills/building-how-to/SKILL.md` | `envsetup.sh`, `lunch`/`breakfast`/`brunch`, `m`/`mka`, release configs, ninja/siso regeneration, module variants (`:32`, `.vendor`), flashing. |
| `soong-config-examples` | `<ANDROID_AGENTS_DIR>/skills/soong-config-examples/SKILL.md` | Passing product/board Make variables into `Android.bp` (`soong_config_set`, `select()`, `soong_config_variable`, `mk2bp`). |

### Device Bringup, Trees, Blobs & Images
| Skill | Path | When to use |
| :--- | :--- | :--- |
| `device-bringup-overview` | `<ANDROID_AGENTS_DIR>/skills/device-bringup-overview/SKILL.md` | Project Treble bringup, upgrading a device tree to a newer Android version, enabling hardware/HALs, early boot failures. |
| `device-tree-structure` | `<ANDROID_AGENTS_DIR>/skills/device-tree-structure/SKILL.md` | Reading or authoring a device tree, product/board makefiles, family/unified trees, device-tree branches. |
| `mainline-device-trees` | `<ANDROID_AGENTS_DIR>/skills/mainline-device-trees/SKILL.md` | Mainline-style device trees (structure, contributing, Android version bumps). |
| `proprietary-files` | `<ANDROID_AGENTS_DIR>/skills/proprietary-files/SKILL.md` | `proprietary-files.txt`, `extract-files.py`/`.sh`, `setup-makefiles`, blob pinning, generated vendor trees, shim fixups. |
| `extracting-android-images` | `<ANDROID_AGENTS_DIR>/skills/extracting-android-images/SKILL.md` | Unpacking `payload.bin`, dynamic `super.img`, sparse images, `boot.img`/`vendor_boot.img`/`init_boot.img`, or `.dat` OTAs. |

### Kernel & Device Trees (DTS)
| Skill | Path | When to use |
| :--- | :--- | :--- |
| `kernel-general` | `<ANDROID_AGENTS_DIR>/skills/kernel-general/SKILL.md` | Pre-GKI vs GKI 1.0/2.0, ION/DMA-BUF, kernel tree layout, defconfigs, ACK/SLTS maintenance, inline/Kleaf builds. |
| `kernel-rebasing` | `<ANDROID_AGENTS_DIR>/skills/kernel-rebasing/SKILL.md` | Importing OEM/ODM kernel tarballs, splitting vendor-drop commits, rebasing device kernels onto ACK/SoC bases. |
| `kernel-making-overlayed-dts` | `<ANDROID_AGENTS_DIR>/skills/kernel-making-overlayed-dts/SKILL.md` | Converting OEM kernel DTS into overlays on SoC vendor trees, splitting base vs `dtbo`, proving blob parity. |

### HALs, SoC, OEM & Hardware Features
| Skill | Path | When to use |
| :--- | :--- | :--- |
| `implementing-generic-hals` | `<ANDROID_AGENTS_DIR>/skills/implementing-generic-hals/SKILL.md` | Writing/extending open-source HALs, APEX packaging, VINTF fragments, control interfaces, binder vs socket IPC. |
| `soc-qualcomm-general` | `<ANDROID_AGENTS_DIR>/skills/soc-qualcomm-general/SKILL.md` | Snapdragon/Qualcomm SoCs, codenames (`msmnile`, `kona`, `lahaina`, `lito`), CAF/CLO tags, `hardware/qcom-caf`, vendor FCM. |
| `oem-xiaomi` | `<ANDROID_AGENTS_DIR>/skills/oem-xiaomi/SKILL.md` | Xiaomi/Redmi/POCO bringup, fastboot packages, MiCode kernel branches, China vs Global units, firmware version IDs. |
| `udfps-bringup-on-xiaomi-sm7250` | `<ANDROID_AGENTS_DIR>/skills/udfps-bringup-on-xiaomi-sm7250/SKILL.md` | Optical under-display fingerprint (UDFPS/FOD): vendor HAL, illumination, SystemUI `pixel_pitch`, `FOD_ZPOS`, `fod_ui`, panel DTSI. |

### Testing & Community
| Skill | Path | When to use |
| :--- | :--- | :--- |
| `testing-how-to` | `<ANDROID_AGENTS_DIR>/skills/testing-how-to/SKILL.md` | Deploying/testing on device or QEMU VM: `adb push`, `logcat`, remounts, tmpfs/overlayfs, `init` restart, APEX install, fastboot/vsock. |
| `community-lineageos` | `<ANDROID_AGENTS_DIR>/skills/community-lineageos/SKILL.md` | LineageOS Gerrit, device port submissions, TheMuppets blobs, charter, `hudson`, `lineage_wiki`, repo naming. |
