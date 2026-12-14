# CPU test contracts

These tests check bounded CPU behavior, dependency metadata and selected driver
instructions. Passing them does not establish GPU execution, physical display,
firmware behavior or arbitrary kernel scheduling.
The same contracts apply to WhateverXe, AppleIntelTGLCompat and their connection;
separate source/bundle locations do not create a weaker quality boundary.

Run `python3 tests/xe_data_access.py <expanded-graphics-pkg>` against a
standard Graphics package expanded with `pkgutil --expand-full`. This follows
the mandatory local dependencies of each OS's actual VA driver and exercises
the production WebKit GPU access decision for their installed paths. The
kernel signing queries are modeled. Safari playback requires a separate test.

`tgl_retained_depth` exercises the Display12 partial-mode callback for RGB
eDP, fixed external DP and DP Alt Mode. It checks 6/8/10 bpc and a 12-bpc stream
with the donor’s reserved dither target corrected or with dithering off, independent port ownership, full modesets, VSC signaling, and
fallback for unreadable DDI, pipe or MSA registers and failed write readback. With the
original framebuffer, `tgl_retained_depth_native` also executes its
`paramsFbCompare` against stale MSA depth and requested transport changes.
The host supplies register readback and the parent mode decision. Panel
output and link training require hardware observation. The 6-to-8 bpc input
comes from the [TL156MDMP01 register captures](https://github.com/WilliamAlexanda/macOS-for-RedmiBook-Pro-15-2021/blob/main/docs/igpu-whateverxe-native.md).

The optional original-framebuffer mode of `tgl_boot_depth` runs the
`hwRegsNeedUpdate` decision on the initial 6-to-8 bpc request from the
TL156MDMP01 record and on the alternative plan for the retained link with
`-wex-tgl-edp-keep`. Without that argument, an 8 bpc boot mode must allow
the native initial and repeated 10 bpc request without changing its plan.
Timing, PLL, M/N and AUX values supplied by the fixture are synthetic.
The fixed donor also compares a same-depth RGB8 request whose planned
PIPE_MISC differs from the running stream. With the argument, an equivalent
physical mode can retain the link after a dither enable change and a new
logical mode record. If dithering is disabled, the native compare ignores
a stale target through the proposed plan while the partial copy records
the live value. A real raster or refresh change, receiver lane loss,
native forced modeset, HDR, DSC or VSC still goes to the native full modeset.
Explicit stop and invalidation retire the boot handoff.
The one-lane HBR input preserves the standard `0x0a` case observed on Tiger Lake.
The physical takeover and subsequent scanout require a separate hardware run.

The original-framebuffer job `tgl_edp_training_rate_native` compiles the full
RELEASE translation unit and runs the production Display12 framebuffer
backend installer against a RAM copy of a qualified donor. The original
DPCD probe and port/lane setup feed its
Combo PLL programming and normal or fast training AUX call. The source PLL
operands are decoded independently. A model of the sink enforces eDP 1.4's
selector rule while legacy bandwidth is nonzero. The [Latitude 7420
table](https://github.com/b00t0x/WhateverXe/issues/21#issuecomment-6779684998)
and [Sharp table](https://github.com/b00t0x/WhateverXe/issues/154) supply
the slot and line-rate expectations. Rate admission, shifted slots, a lower
explicit native request, the board's 3.24 Gbit/s mode, extended caps and
recovery from base fallback, preservation of a usable base cache when
refresh reads or table qualification fail, table-only cache hits without AUX
traffic, requalification after native invalidation, rejection when the port
configuration changes during qualification, requalification after a board or
platform limit change or a replacement port configuration, rejection of a stale
maximum when extended refresh fails after a configuration change, and
first qualification, requalification and refresh rollback across AUX-time
owner, transmitter ceiling or native validity changes. Both writers use
the live slot and preserve an established maximum on a failed table read.
The donor's `doLinkTraining` issues consecutive explicit RBR requests without
a capability probe, with and without a selector write error on the first
request. It also retries RBR after a failed staged DSC read restores the
same panel's base capabilities and retires an absent HBR2 maximum. A live
change supplies the next automatic maximum after native training returns,
while the current clock and receiver writes use the current plan. Before
any subsequent mode planning, the native `dpta` connection attribute
reports that same maximum in `IOFBDPLinkConfig.maxBitRate`. The replay
checks a lower rate after successful explicit training, preservation
when a table recheck is interrupted, and retirement when the rate disappears.
After a
confirmed drop to HBR, a normal probe can recover restored HBR2 and keeps
the qualified HBR on a transient table read failure. An explicit HBR2
request can also train from the lower cached maximum. Publication requires
the same owner, ceiling and valid native caps. An empty or unrepresentable
table clears the maximum and leaves a previously qualified panel eligible
to retry an explicit native plan against a later live table. During extended
capability reacquisition, one-shot and persistent `0x010` faults preserve
an in-limit HBR ×2 automatic plan and allow a direct native HBR ×2 retry
in both training paths once AUX recovers. The replay injects ceiling changes
in both directions as source policy inputs. Warm and staged refresh failures
keep later qualification pending, while a newly excluded or absent maximum
is retired. An otherwise valid explicit rate can still train directly. A
ceiling change while verifying the table or writing the receiver stops the
affected attempt and permits a later retry on the same endpoint. A failed base
read during a configuration replacement blocks training only with confirmed
table ownership. Unknown and known legacy receivers still take native HBR.
Cached extended caps across a later AUX failure, external DP, AUX probe and
training failures/retries and donor admission are covered. A native path
refusal must leave the sink untouched.
Fast-to-normal fallback tests late commit, reuse of the committed rate, and
termination before training patterns after a failed transaction. The legacy
writer keeps the native continuation even on a raw AUX failure. The installer
also runs with short route placement unavailable, a profiling counter moved,
and one failed write-site patch.
The end of the replay supplies the result after the native link setup write.
MMIO, Lilu routing, AUX transport and physical training need separate
observation. An optional `--baseline-source` argument to the standalone
script compiles the predecessor and exercises its AUX and training routes
with the same donor and panel inputs.

The `tgl_no_edp` CPU job exercises the actual low-level AUX wrapper for the
explicit `-wex-no-edp` wiring choice proposed in [issue #218](https://github.com/b00t0x/WhateverXe/issues/218).
The donor's embedded-panel role (type 2) and existing DP/HDMI role conversion
are the independent routing basis: physical DDI0 alone does not prove absence.
The job retains ordinary panel requests, external DP/HDMI on DDI0, every other
DDI, alternate backends, null inputs, native arguments/results and pre/post
observer payloads. Only the explicitly absent panel fails before transport or
packet reads. Five semantic mutations check the DDI, opt-in, role, native path
and failure result. Upper native power ownership is unchanged; the original
`tgl_aux_native_native` and TC-lifetime jobs protect that separate boundary.
This CPU job does not measure boot delay or physical display behavior.

`tgl_combo_aux_firmware_native` takes a RELEASE WhateverXe binary built from
the matching source (`--wex-release`) and a qualified framebuffer (`--donor`).
It runs production OpRegion acquisition and Display12 AUX route registration,
then invokes the donor's port enable and disable. The model supplies kernel
mapping and the physical ACK for a powered AUX well. It checks the reference
before the actual buffer write, AUX availability while the buffer is enabled,
and balanced release after disable. The BDB General Definitions fields from
[#251](https://github.com/b00t0x/WhateverXe/issues/251) supply an independent
route case. An external DDI collision leaves the dedicated eDP AUX usable.
Collisions on the eDP DDI or AUX itself and a mismatched native DDI do not grant
the reference. The standalone script accepts paired `--opregion` and `--vbt`
to replay the original attachment. Panel response and physical display require
hardware observation.

`dp_channel_equalization_native` uses the same RELEASE binary and framebuffer
inputs. It places the selected source link and a DPCD response trace at the
normal Apple training entry and executes its real Phase 1/2 loops, native
training-pattern writes and completion/failure consumers. The
[#272 trace](https://github.com/user-attachments/files/35687480/wex-ioreg.txt)
has all lane flags set while the interlane alignment bit is clear. Compare
one-lane eDP, four-lane external DP, delayed alignment, missing alignment,
and missing symbol lock, including the last lane of a four-lane link.
An AUX timeout followed by a valid reply can finish the same training.
The replay checks the native wait before the next read, preservation of the
last drive and lane settings after an error, and the shared poll limit for
transport errors and valid but incomplete replies. Completed-looking data
from an unsuccessful read cannot complete training. The receiver and
source PHY are modeled. The installer must reject a loaded donor that skips
the wait, changes its callee, or drops the poll increment. Physical
equalization requires a hardware run.

### Scanout exchange in `display13_scanout_native`

Run on x86-64 macOS with the fixed c004fc1a framebuffer, bd1a21f5 graphics
driver and the matching RELEASE executable in its build directory.

```sh
python3 tools/test.py --only display13_scanout_native --require display13_scanout_native \
  --donor "$FB" --accelerator "$GPU" --wex-release "$WEX"
```

The replay checks both donor hashes and the RELEASE manifest against the
executable and its sources. It invokes the linked framebuffer installer,
then the installed initial allocation branch at 6770a and the original
setDisplayMode at 30f10 in RAM. The C++ fixture uses the build's compiler
options to supply private layouts, vtable slots and boot state. Allocation,
release, setup, backing inspection, publication and cleanup run in the
product and the two donors. Corrupting a callee, import, stack operand,
status consumer, write or route must prevent the affected installation.

The independent expectations come from the allocation bool consumed at
6770f, the GPU allocation and map reference lifetimes at 7e5b2 and 7e772,
and the mode caller's order and logical error branch at 31199. On failed
exchange neither base selection nor the store may run. A later inspection
failure can follow one store. Both must skip mode, logical allocation and
transaction, balance notifications and return failure. A 1920×1080 timing
with bit 4 at +14 set requests the logical buffer. Failure at 31790 must
preserve the completed mode call and return its allocation error. Check
both exchange directions, base zero, unchanged backing, extra slot and
partial PTE ownership, nested calls, single and multiple outputs, the DSI
skip and Alt ownership loss. The Alt replay below covers legitimate stops.

Use `--case lifetime` to follow allocation at 31790 through the logical
GPU path (7e2cc) and AGDC resource release (6ba08). Test both immediate
release and an intervening mode without a logical buffer. The accelerator
unwinds failed map creation at 7f77f and increments the record count only
on success. A rejected private record must be freed once before the closing
notification. Keep the original error, the configured scanout and any other
owner. Check the live pointers, reference counts and fault as well as the
return value. Without that cleanup, multi-output retirement rejects the
release. The single-output caller clears EAX at 6ba3f even if the GPU
surface remains. A successfully published logical buffer stays live until
the next mode releases it. Timing queries, path stop and removal are modeled.

For comparison, run `python3 tests/display13_scanout.py "$FB" "$GPU"
--product "$WEX" --source-root "$SOURCE" --case ok --case gpu` against
each matching build. Swapping the two private publication and setup thread
fields should preserve both results. Forcing setup to report success after
failed GPU allocation should let mode and transaction run and fail the
counter check. The original unchecked exchange also selects and stores a
base on that failure. The separate record shortage case intercepts an
invalid slot before the table read.

Lilu routes, IOKit objects, successful cursor preparation, disposal,
platform selector dispatch, locks, interrupts, registers, OS allocation,
mapping, timing validation, hardware mode and stop operations, transaction
and notification recipients are modeled. The replay uses synthetic failure
inputs. It cannot establish real memory pressure, concurrency, physical
output, GPU operation or recovery.

### Firmware peers in `display13_alt_boot` and `display13_alt_boot_native`

Use VBT child records with HDMI and USB-C on ADL-N and ADL-P, with
and without eDP wiring. Exchange the two external routes on pipes A/B.
Linux v6.12 `intel_tc_port_init_mode` describes a legacy-only ownership
workaround. The WEX DP Alt route requires owned Mode 3 for either role.
A legacy electrical state on that wiring cannot be reacquired by the
normal probe in Mode 4. Refuse it before stopping any pipe. Preserve
fixed DP and DSI controls in `display13_boot`.

Check the bootstrap through idle-port cleanup, GGTT validation and
normal boot admission. Model the BAR, power responses, frame latches,
PCI reservation and mapper. Keep the original Alt primary through the
native adapter tests, including capability loss. For an Alt secondary
check that the PLL and ownership are returned only after idle, then
supply an HDMI boot path to the power bridge. Bind the probe policy
through the production adapter, exercise absent, legacy and Alt HPD
and use the resulting Mode for cold acquisition. Loss of ownership
during stop must leave pending resources intact. Inject a single cleared
owner bit or an all-ones read at the enable check, the buffer disable
posting read and the idle wait. Require zero writes on the first case
and no further writes on the other two, even if the next sample would
report ownership. The native run checks route installation and the base
Mode store. It does not generate hotplug events, train the retired link
or prove a second active display.

### First SST comparison in `display13_alt_boot` and `display13_alt_boot_native`

Keep the query caller boolean. At the setting caller, sample the boot
adapter separately from live TC ownership checks. After both receiver
reads, a single all-ones DDI_BUF_CTL cannot establish continued ownership,
even if the next read has bit 6 set. As with a cleared owner bit, require
an abort before either configuration branch, no logical allocation and
no later stop or retry under that lease. With ownership intact, preserve
partial setup on a match and full setup for a changed rate, a native mode
difference or a receiver read error. Only the native mode executes the
patched caller branches. Register samples and sink replies are modeled.

### Two active outputs in `display13_alt_boot_native`

Run with the pinned TGL framebuffer. Compare a transferred DP Alt Mode
with a later connection after eDP boot. Start offline with a running
external SST on B and a surviving panel on A. Keep the real offline
selection, controller and plane disable, TRANS_CONF wait, port HAL and
clock dispatch. Require native bindings for both outputs on the same
controller and recheck the panel after offline. Sample driver requests
at the first PLL wait. Check the writes and their order through the WEX
transcoder, DDI and PLL adapters. After modeled retirement, execute the
native resource release through PG and Mode 0 and check a later panel RGB
request at the comparison branch and MSA register. Cover an extra AGDC
PG3 reference and its later return separately from the port leases.

Intel TGL Display Engine Vol. 12 pp. 147–148 and 408 distinguish the
pipe stop, port stop, link power and AUX lifetimes. Linux v6.12
`intel_tc.c` uses the ADL-P PHY ownership handshake. A transferred
logical reference alone gives no authority to clear a borrowed driver
request. Check driver bits separately from state acknowledgements.

For the one running Alt SST, the routed TC clocks take over the firmware
DDI_IO request after the same Mode, path and power object are published.
The first stopped link can release it before PLL shutdown, even during
reconfiguration. The same Mode takes over its legacy AUX request
independently. It holds the cold block across link stops, through native
reset and until the last AUX user has finished, before PHY handback.
Compare both driver masks with a later connection that requested both
wells. Test a native get and a busy command during unlocked reset, failed
AUX release, suspend, independent acquisition and a later borrower. A busy pipe keeps both requests. Keep the panel, other ports and
PW dependencies intact.

`display13_alt_boot` and its native mode also model PLL responses around
temporary stops, repeated workloop setup, a new borrower and reconnect.
Test a nested DDI user, an AUX command, failed publication and lost PHY
ownership. Inject a single missing owner bit on each buffer read during
stop, restart, PCS preparation and before PHY return. Check that TC writes stop on the
observed loss and the surviving DDI reference and PLL state are preserved,
even if the next sample has the bit set again.
`display13_power_bridge` supplies the handoff decision to test
sharing across leases, failed posting readback, generic put and suspend.
`display13_shared_restore` checks expiry on power loss with power restore
and publication modeled. CPU replay cannot establish firmware inactivity
or exclude an independent driver writing the same request on a live OS.
The fixed donor continues after 20 unsuccessful polls. Neither its zero
return nor its path state authorizes WEX to release a live link.

The panel handoff, remap and wake, connection result, interrupt delivery,
MMIO responses, recursive locks, trigger, scaler, audio, transport,
backing retirement and path list operations are modeled boundaries. PG
calls use the production bridge without the kernel gate. This replay
cannot establish physical power removal, panel visibility, asynchronous
progress or recovery from a hang.

## Maintaining test contracts

`tgl_vdenc_cpp` checks legacy AVC VDEnc conversion within a padded native-owned
segment against Intel media-driver 20.1.1 Gen9 KBL/Gen12 packet definitions and
the Gen12 AVC writer. Preserve bound resource addresses, preceding/following
commands, valid flush lengths and neighboring segments. Expand mode, DS surface,
buffer and walker packets; translate the surface-format field and supply the
walker width from source geometry. Unmarked, Gen12, other-codec and malformed
inputs leave the native bytes unchanged. The marker uses four valid MI_NOOP identification words before the native
finalizer's zero alignment and two-word BB_END trailer. Verify that framing
and consume the marker before native submission, preserving the trailer.
The paired VA owner reserves padding and closes that whole range under its
original lock; this CPU test does not execute that owner or produce video.
Gen9 MFX status and general-purpose register stores use the corresponding
Gen12 offset from the executing VCS, following Intel's `mhw_mmio_g9.h`,
`mhw_mmio_g12.h` and `MhwMiInterfaceG12::AddMiStoreRegisterMemCmd`.
Check both old VDBOX instances, unobserved status registers, preserved result
addresses/GTT choice and unchanged already-relative or unrelated accesses.
The Gen12 AVC one-on-one reference contract also requires moving active
I/P references from the native DPB to MFX slots 0/2/4, updating the list's
frame-store IDs, and carrying each resource's compression bits. Its basis is
Intel `codechal_vdenc_avc_g12.cpp`, `AddMfxPipeBufAddrCmd` and
`AddMfxAvcRefIdx` in commit `54492c0d175f298c8a2ef90955febeef30837792`.
Check every source DPB slot, 1–3 active references, duplicate pictures, entry
flags, multiple slices, inactive data and bytewise nonmutation on disagreement.
B-reference adaptation is not implemented by this conversion; it is not covered
by I/P qualification. Native binding and hardware pixel fidelity are separate
boundaries from these synthetic packet tests.
`tgl_vdenc` compiles the full production `kern_xe.cpp` with the RELEASE build
command and runs `XE::processTGLAccelerator`, including its preparation,
admission and framebuffer-only paths, in a RAM image. The replay requires
an x86-64 macOS process and the build's MacKernelSDK and Lilu headers. The
fixture supplies Lilu symbol lookup and routing, IOKit property publication
and the native base-finalizer leaf. Unrelated hardware and kernel services
are unavailable in the fixture, so accelerator admission is unready.

The pinned Tahoe accelerator assigns distinct end-command-stream entries to
Media and Main. The optional Media route must be in place after scheduler
setup and before admission, without a copied-prologue trampoline from the
RIP-relative Media tail. Dispatch through the Media entry and check the Gen12
AVC packets and relocated store at packet boundaries in the submitted batch.
A missing route follows native dispatch and presents the legacy batch. Check
one native call, unchanged arguments and return value, and descriptor cleanup.
Main and Media batches outside the conversion contract keep their native bytes.
Both modes cover scheduler ready and unready and check that Alder Lake-N DSI
backing setup precedes scheduling. The wrapper preserves the descriptor and
neighboring segments before native finalization.
Lookup, size and route failures leave VDEnc unready and preserve accelerator
initialization. Framebuffer-only mode installs its probe guard without
attempting the Media route.

`tgl_vdenc_native` requires `--accelerator` and repeats the checks with the
pinned Tahoe donor. It uses the relocated Media and Main vtable slots,
executes both original thin tails against the recording base finalizer and
checks rejection of changes to all 69 guarded bytes. The replay restores
the original bytes before executing either tail. Kernel patch writes,
physical accelerator admission, GPU work and video output require separate
tests. The registration replay uses the kernel object built with RELEASE
options. The CPU job also repeats the routed descriptor and stream accesses
with an ASan/UBSan-instrumented build and sanitizer-managed buffers. That
pass loads the current shared CPython library in the sanitizer host. The
packet-only `tgl_vdenc_cpp` job separately exercises converter inputs under
ASan and UBSan.

`tgl_push_wait` executes the production scheduler wrapper and native-layout
reader through a modeled address space and an independent queue consumer. A
test-only recorder wraps the real policy call and preserves its arguments and
result; the production wrapper publishes readiness and carries no live wait trace. The
fixed TGL donor uses a 512-entry per-stamp queue, 25,000 sleeps of 100 microseconds,
and native enqueue/reference/notify ownership. Under saturation, forward
retirement or the same wait head's unfinished dependency may keep making
progress while that fixed allowance expires. Refresh only for relevant progress;
retain the full native retry allowance when it stops. Unrelated stamps, a changed
head/dependency, backward stamps and progress after a dependency target has been
reached cannot extend the wait. Empty capacity and malformed bindings delegate
to native; never claim enqueue success without native returning success. The
fixture covers wrap, ownership changes, native arguments/results, timeout and
semantic counterexamples. Native getStamps, sleeping and enqueue bodies are
recording leaves. `tgl_push_wait_native` requires `--accelerator`, runs the
production registration against a pinned image, and checks all guarded queue,
retry, stamp-stride and dependency-consumer bytes, symbol failures and both
partial-route outcomes. The two external call operands are BRANCH relocations:
replay KXLD's signed displacements before registration and vary image and KPI
placement. A kernel collection can bind through a single RIP-relative import
stub and slot outside the kext. Confirm the opcode, the complete bounded reads,
and the final Mach KPI callee. Unresolved operands, changed instructions,
wrong destinations, cycles and inaccessible stub or slot memory fail.
Kernel locking, hardware retirement and physical display
behavior require live validation. The reproduction ordering and progress-based
backpressure were reported by gupaixao in
[issue #139](https://github.com/b00t0x/WhateverXe/issues/139).


`tgl_blit_copy` executes the production texture-copy decoder wrapper. Metal's
tracked-resource contract requires the preceding render's events to exist before
a later copy consumes them. The fixed donor's fill (0x30002) and buffer-copy
(0x30003) entries already replay pending rendering; texture copy (0x30001) only
does so conditionally. Captured native command streams and independent rectangular
stencil pixels distinguish the missing handoff. The wrapper preserves all nine
arguments and the native result, including invalid-resource errors, and leaves
other tokens and malformed headers to native validation. With no pending render,
the native replay is a no-op. Tests protect these boundaries and detect omitted
replay, wrong tokens, invalid-header admission and changed context arguments.
The optional `tgl_blit_copy_native` mode requires `--accelerator` and executes
the production installer on a pinned donor in RAM. Every guarded byte, symbol
and size failure, plus failures before/after route installation, must preserve
unprepared readiness; the registered callback must be the production wrapper.
Native replay/decoder bodies remain recording leaves. Kernel write protection,
GPU visibility and physical displays require hardware validation. Replaying
before native resource validation can submit preceding valid rendering earlier
for an invalid resource reference; it must not change the copy's rejection.


`tgl_heap_depth_native` requires `--accelerator` and covers the production
heap-depth installer plus the exact donor's dirty tests, queue replay call and
selected-entry propagation into depth resolution. ResourceInfoEntry owns the
selected texture's Hi-Z offset at +0x1c. The donor's resolver consumes that entry,
so its parent resource's embedded offset cannot decide a heap suballocation's
resolve requirement. The native and heap Metal pixel reproducers from issue
[#204](https://github.com/b00t0x/WhateverXe/issues/204) independently demonstrate
the consequence. CPU cases vary parent offset, selected offset and dirty state
independently. They retain ordinary allocations, clean entries and entries
without Hi-Z. Every guarded byte, symbol failure and either patch-write failure
must preserve the image. Mutations `render_parent`, `compute_parent`,
`wrong_entry_field` and `omit_rollback` must fail. Entry selection is supplied,
queue replay and final submission are recording leaves, and kernel write
protection and GPU execution remain outside this CPU check. Run the unchanged
Metal pixel reproducers on hardware to qualify the correction.
The correction and independent GPU reproducers were contributed by Rulez777
in the [Surface Laptop 4 project](https://github.com/Rulez777/Surface-Laptop-4-Tahoe-Hackintosh/tree/be9491b67ea0c9c021cff3dc6b0b985f4fa33b34/research/graphics-v017-tests).

`tgl_recovery` runs the production wrapper and helper against ABI-matched
reset, scheduler, event-machine, submit and wait callees. The exact TGL donor's
successful non-render branch provides the increment/submit/one-second wait
sequence; only Blit uses it here. For other engines and failed resets the ICL
single-pass ordering and accounting remain mandatory. The fixture checks the
real affected channel, two reload points, raw timeout polarity, no stamp on an
absent affected channel, bounded call counts and published outcomes. Semantic
mutants exercise lost or duplicated work, erroneous gating and failure effects.
This CPU check does not execute the donor's callback bodies, Lilu installation,
IOAccel locking, GPU execution or stamp retirement. The exact donor guards and
an observed live recovery are required at those boundaries.

`tgl_reset_poll_native` executes the production installer, naked bridge and
bounded full-width GDRST helper inside the fixed TGL reset body. It preserves
native scratch writes, forcewake release and context-replay/false exits, checks
the VECS bit above bit 7 and detects timeout, truncation and cleanup mutants.
MMIO acknowledgement, time/forcewake and the scheduler replay leaf are models;
this does not establish electrical reset or GPU progress.

`tgl_recovery_native` takes `--accelerator` and `--ioaccel`.
The accepted Big Sur through Tahoe originals execute eventTimeout, FIFO restart,
diagnosis selection, native stamp resubmission, stamp comparison/deduplication,
fence notifier/list retirement, the real BlockFence client payload callback and
the synchronous finish_fence_event caller. Native IOAccel owns the synchronous wait, its shared
cache writeback, interrupt deregistration and wait-time accounting. The replay
checks both an already-reached target (zero wait time) and a normal arrival
inside the wait (the same duration reaches both reporter channels). It also
checks late fence retirement once and a subsequent normal submission. For Compute, the native watchdog
progress check cancels a stale restart before the engine halt and admits a still-stalled channel.
The exact timeout routine returns the affected channel to FIFO while RESET_CTRL
indicates readiness. The device model clears that hold on an acknowledged
domain reset and retains it on an unacknowledged one. Neither readiness nor
the scheduler returning to the running state delivers a pending client fence.
Compute and media run the donor's beginReset, ring rebuild, updateRingTail,
endReset, descriptor selection and SQ/LOAD stores into RAM. The output records
both the command producer's tail and the context image tail after restart.
Dropping LOAD or clearing the force-restore flag must fail before any stamp
is supplied. CPU submission does not establish GPU execution.
The notification cases take hardware stamp arrival as an independent input,
using the address and value decoded from Compute PIPE_CONTROL or media
MI_FLUSH_DW. Kernel scheduling/locks, VM mappings, forcewake, interrupt
delivery, diagnostic report publication, idle accounting, DMA and normal
scheduler enqueue capacity remain modeled. An observer bounds the native
pending-wait case in a child. A permanently missing stamp can leave callers
waiting. The retained state does not establish recovery, safe teardown or idle.

Apply these rules to implementation changes and test additions, corrections,
merges and removals. An existing passing test is not an approved specification.
The [check inventory](#independent-expectations-and-boundaries) describes selected
checks; it is not certification of every assertion or of the entire suite.

Before a change, identify the intended behavior and retained behavior, then
choose the production paths and tests needed to protect them. Keep a short
description near the test, in this document or in the change description:

| Record | What to identify |
| --- | --- |
| Contract and basis | Accepted capabilities, required effects, owner/order/failure rules; specification, reference implementation, exact donor caller/consumer or immutable positive history |
| Tested path | Production entry, input producer, state propagation and consumer; explicitly modeled prerequisites and hardware/OS boundaries |
| Counterexamples | Invalid rejection, missing work, wrong delegation, duplicate effects or another plausible error that must fail; valid inputs and meaning-preserving variations that must still pass |
| Execution and limits | Required modes/inputs, tested source and result locations, omitted paths and conclusions the check cannot support |

Reuse an existing description when it still applies. Do not create a separate
form for every assertion or copy implementation conditions into an oracle.
Synthetic cases need a contractual basis; retained readouts need provenance.
Capacity, bit position, OS metadata and layout should vary independently where
the consumer contract allows it. Previous positive inputs remain independent
protections; previous negative inputs must not freeze an admission limit.

WEX owns the required adaptation for target Xe-LP devices, including reused
native paths. A branch declining work must reach another correct WEX handler
or a native path expected to work for a stated reason. Preserve shared handling
for the same contract and split confirmed differences. Test both responsibility
gaps and wrong backend selection. Mismatch with an observed configuration,
resource tuple, build metadata or fixture size alone is not a rejection reason.
Preserve actual ownership, input-safety, ABI and fixed-donor identity guards.
If a required operation or ABI cannot be established, keep the corresponding
consumer unready and record the missing capability. Refusal is not completed
support for that capability.

For new CPU behavior tests of this repository's C/C++ code, compile the production
source directly. Exercise the caller that makes the decision and observe its
effect at the consumer.
When a kernel or build dependency requires an adaptation, document what it
replaces and the assumptions it introduces.

A changed test has a user too. The next maintainer needs it to accept another
valid implementation and to reject a defect for the right reason. Before
using it to qualify the product, follow how it obtains the implementation it
exercises and how it decides the verdict. Identify what must be the same from
the selected implementation through to the consumer for the test observation
to apply to the product. Observe that assumption on the product side from its
own inputs and settings. Compare the two observations for the same input or
state, and repeat the product observation for a changed control. When the
assumption concerns compiler selection, use the available
[definition comparison](#comparing-compiler-selected-definitions) as needed.
Choose and run controls for both
ways this process could misclassify a change. Derive each expectation from
the contract and each variation from a real assumption of the test. Varying
product inputs covers an assumption of the test only if that comparison
actually exercises it. Record the prediction, observation and command.
Reuse existing evidence for the same assumption.
An explicit `true` prerequisite is still a model assumption: identify how the
real producer establishes it and test the connection where required. Do not
auto-enable fields or dependencies discovered in production source. Check the
effect at the consumer, including failure, retry, reentry and missing events
where relevant. A successful return or internal ready flag need not mean that
the requested work occurred. For shared notifications, model native ownership
and delivery as well as WEX calls.

On failure, compare both the test model and production against the independent
contract. Fix the incorrect side, which can be both. Distinguish fixture API
updates from changes to expected behavior; record the basis for the latter.
Do not delete a valid input, add a success stub or skip a mode to make a known
defect pass. Do not restore an obsolete candidate policy merely for an old test;
establish whether its original requirement was valid and where it is protected.
If the contract remains unresolved, keep that uncertainty visible.

Before deleting or merging tests, identify each useful contract, boundary and
counterexample and where its protection remains. Move unique protection first.
Keep useful structural lint labeled as such; neither test counts nor source
spelling can substitute for behavior checks.
For important contract changes, demonstrate a relevant semantic fault failing
at the intended behavior assertion. Reuse suitable existing counterexamples;
extraction/compile failures are not evidence of detecting the intended defect.
Do not require a global mutation score or a new framework.

Register new scripts and modes in `tools/test.py`, with distinct job names,
required inputs and correct kinds. Shared helpers need registered callers.
Run the modes required by the affected contract with `--require`; the default
CI command does not supply optional original inputs. Registration completeness
does not prove requirement coverage. Keep per-run failures and omissions,
including when a later run resolves them. Combine complementary runs only when
their source, fixtures and input contracts correspond; do not select passing
fragments to hide unresolved failures. Update the relevant descriptions when
contracts, boundaries or modes change. Report those boundaries, required-mode
results and limits before aggregate counts, and keep build and hardware claims
separate from CPU assertions.

## Selecting and requiring checks

```sh
python3 tools/test.py --list
python3 tools/test.py --only profile_admission --only display13_power_dispatch
python3 tools/test.py --accelerator /path/to/AppleIntelTGLGraphics --only tgl_gt2_urb_native --require tgl_gt2_urb_native
```

`--list` includes modes whose inputs are absent. `--only` is repeatable and
accepts shell-style patterns; quote patterns to keep the shell from expanding
them. `--require` also selects its matches and makes missing inputs a failure.
Always include `--only` to limit a run. With just `--require` the runner
still selects the full inventory.
Default CPU checks can succeed with optional binary checks skipped. The result
records those omissions; that success must not be described as binary replay.
The `binary-check` kind means an original input was supplied. Individual
checks may validate bytes, execute selected instructions, or both; it does not
mean that the complete original driver executed.

Each invocation creates a new directory under `build/tests/run-*`, or uses the
new directory supplied with `--output`. Each job has its own `test.log`.
`results.json` records passed, failed, skipped and not-selected jobs. Core C++
jobs with the same stem as a Python adapter have an explicit `_cpp` suffix;
both run and neither result overwrites the other. `fully_executed` refers only
to this job inventory, never to hardware/function coverage.

Compile and execute stages are distinct for direct C++ jobs. Python replay jobs
report a script stage; their inner extraction/compiler/runtime diagnostics are
in the log, rather than being classified from a return code alone.

The original Apple inputs are optional, local and untracked. Use the exact
inputs accepted by each replay. Kernel and host modes also need Lilu HDE via
`--hde-source`. Do not put Apple driver files in this repository or public CI.
Additional modes declare their inputs explicitly: `--linux-tables` accepts
`intel_ddi_buf_trans.c` for the DKL coefficient oracle; `--ccs-records` accepts
retained JSON `records` with `after.aux` and sixteen `after.words` for an aux-state
reproduction; `--pcode-donor` supplies the distinct original required by the
eDRAM diagnostic. Its audit copy stays in that job's output and is not deployable.
The outer-ring check uses current production source unless `--outer-source` is
explicitly supplied. These input identities do not restrict runtime OS updates.

Every standalone Python script has an enumerated mode. `production_source.py`,
`pmap_kernel_contract.py` and `compat_test_support.py` are shared helpers exercised by registered callers.
The registry contract checks that newly added scripts are not silently omitted.

### Comparing compiler-selected definitions

When a test conclusion depends on the compiler selecting the same definition as
the RELEASE build, select the production translation unit and the functions that
make the decision.

```sh
python3 tools/test.py --only 'check-name*' \
    --verify-production WhateverXe/source.cpp --production-function 'Class::entry'
```

Repeat `--production-function` for other definitions in that translation unit.
This diagnostic uses the default RELEASE build settings and the usual
`MacKernelSDK` and `Lilu.kext` paths. The RELEASE compiler uses the environment
from before the test starts and the repository root as its working directory.
The observed test compiler uses its own working directory and environment.
Supply any original-input arguments and
`--require` needed for the selected modes. For a fault-control copy, add
`--production-source /path/to/control.cpp` and arrange for the test to compile
that exact file. The selected product build command uses that file too.

Each executed job records `production_selection` in `results.json`. Its
`test.log` shows the observed compiler invocation, the RELEASE invocation and
definition differences. Differences or insufficient evidence fail the selected
job. The diagnostic observes direct Clang object compilation by the runner or
by the Python test's subprocess calls. Extracted implementation text, an already
built object, a shell build that hides Clang, or an ambiguous definition leaves
insufficient evidence. When an observed compile differs, comparison stops that
invocation. A test without an observed compile can run before the diagnostic
reports missing evidence.

The comparison covers Clang's printed definition of each named function. A
harmless difference in the printed definition can require inspection. A match
covers those definitions under the two observed compiler settings. Consumers,
linkage, generated machine code, fixture assumptions, and hardware behavior
require their own evidence.

## Independent expectations and boundaries

Display13 panel selection and boot handoff have independent inputs.
`firmware_readout` and `display_contract_adapter` retain Display12 external
startup on a complete miss, including unsupported PWM controllers.
`display13_tiling` carries a VBT result and a separate active transcoder
through the pre-native start wrapper. It distinguishes optional panel hook
loss from a missing common operation and a changed boot selector.
`display13_boot` compares ordered external-only writes with an idle panel
present. It also models a retained eDP on either Combo port with external
peers, including a TC link with Mode 3 ownership. Inject an invalid last
pipe, changed PPS/PWM, invalid backing or a secondary panel. With the
other Combo AUX on, a missing panel AUX status must leave all peers
untouched. Keep the write history from dual-GOP entry through idle TC
release. Reject missing PW1 ownership, an unexpected fourth well, and
persistently busy AUX or a live PLL on an unused port before HDMI shutdown.
On an external-only board, simulate AUX completion during the former
frame drain. Require the same writes as idle, no writes before completion,
a bounded timeout and no AUX reads after power loss. Recheck
the idle port after the GGTT walk and again after parking in case an
AUX command has started.
For a routed TC HDMI, fixed DP or Mode 3 DP secondary, start AUX during
the GGTT walk, while draining frames, at PLL shutdown or at the final
buffer read before ownership release. With a
busy last port, even the first secondary must remain untouched before
the first write. Compare HDMI and fixed DP secondaries with a command
that finishes during the normal frame drain against the idle write trace
and the retained DP reserved-prefix certificate. Include a command that
spans two secondary drains in a three-GOP boot. A command still busy at
clock shutdown must leave the TC gate and PHY ownership intact.
With two TC peers, inject a command on the retiring DDI during each
possible AUX read of the other DDI after PLL shutdown. A command on
a returned PHY must not block the next teardown. Also check the
handoff boundary when gating an unused TC port.
A TC HDMI peer with DP transport still enabled must prevent all stops,
even in the last slot. Retain the primary and exercise the DP shutdown sequence.
Run accepted links through NativeBridge and holdDPBootAUX
with and without an inherited AUX request. The MMIO
fixture models frame progress and hardware acknowledgements. Physical
link survival and a subsequent lid-open are hardware checks.

`display13_training_lease_native` runs the c004fc1a fixed FB0 path
request through the production add hook and the donor's path pool. It
checks both the FB path list and pipe map with zero to three busy pipes.
A simulated lid callback updates the cached state before allocation.
Both allocator calls run through the production hooks. Exercise a
pre-existing panel reservation and reuse of A after a panel on B or C,
including the external training reservation and its adoption. Preserve
native preference and reject stale, joined and mismatched panel owners.
Run the donor AGDC configuration test before allocation, including both
single-path branches, a two-path request and a wide joined mode. Check
the returned eligibility field, the native reservation and adoption.
The fixture installs the production call replacements via local stubs
and models port-index lookup. Lilu routing remains a hardware check.
Panel activation, HDMI retirement, the lid callback and plane programming
are modeled or outside the native allocation check. Check physical HDMI before opening the lid as well as after it.
An unconditional retry can produce a black output while macOS reports
the display online.

`display13_cursor_resize` runs cursor watermark enablement for each pipe
and DBUF update mask. The native FB mutex, register writer and packet
append are modeled. Require all nine writes and the surface trigger with
only peers updating, and no writes during a same-pipe update. Exercise
primary and cursor flush through latch and retirement while a peer expands
its primary. Advancing only the peer frame, withholding the live surface,
changing the watermark or updating the target must prevent retirement.
Clock, binding, frame progression and native flush are modeled.
`display13_dbuf` checks that one frame ACK preserves a peer's pending
allocation and power. Real overlapping callbacks require hardware evidence.

| Check | Expectation and source | Boundary and exclusions |
| --- | --- | --- |
| `compat_exports.py` | Fixed `c004fc1a` donor imports, native DSB caller/field producers, mapped-memory extent, contiguous Gen12 PTE address encoding, DSB manager dispatch and zero-success return | Compiles the complete Compat translation unit with kernel/IOKit boundary mocks, retaining export asm names. Executes MMIO, DSB allocation/zeroing/PTE installation/publication, failure/retry, clock and lifecycle. Hardware DMA, the system mapper and actual DSB queue execution are outside this check |
| Graphics activation (`compat_exports.py`, `host_publication.py`) | Either component alone must preserve firmware graphics; native drivers may start only with an active, compatible WEX plugin. Activation ABI 1 is a runtime registry token, independent of EFI/AuxKC linking | Executes the actual accepted pluginStart body, token publisher and complete Compat start consumer. Missing, malformed and incompatible tokens reject start. The early callback may copy read-only firmware facts after PCI publication; it must not initialize/configure the GPU. Actual host dispatch ignores unrelated notifications until a Graphics image arrives, then initializes once. Lilu's shouldLoad decision, OSKext dependency failure propagation, AuxKC construction and GOP scanout require separate loader/hardware validation |
| `firmware_readout.py`, `firmware_panel_identity.cpp` | Intel OpRegion mailbox 5 and Linux v6.12 `intel_bios.c` BDB 41/42 PNP identity: exact-date match precedes an undated match; for panel type 0xff, on Display13 use the i915 profile-zero fallback only after a complete lookup finds no match and the 16 profiles differ. Identical child records have the same ownership; conflicting records do not | Actual early acquisition, inline/external VBT, owner cache, wiring, PPS delay and PWM consumers. Explicit indices and LFP2 are retained. Equivalent consumed facts remain usable without claiming an index; divergent matches, malformed pointers/EDID and conflicting children cannot supply panel routing. Mapping and MMIO are modeled. Snapshot loss, foreign ownership and disconnected EDID mutations fail. Physical mailbox availability and output remain hardware boundaries |
| ADL-S initial panel mode (`adls_panel_pwm.py`) | Fixed donor reset starts Combo mode0 before mode1 publication. The bound internal panel, controller/access association and PG1 witness independently establish PWM ownership | Production LightUpEDP wrapper captures PWM in mode0/1, then delegates once. Native mode checks the reset producer and executes the PWM tail for the first mode0 cycle and subsequent mode1 cycles. Restoring mode1-only admission fails semantically. No claim of a complete ADL-S cold engine reset or physical panel training |
| Deferred Display13 clock (`display13_training_frontend.py`) | Exact donor stop caller defers clock removal until DDI buffer/transcoder stop. Reentry with the same owner/value is the same pending operation | Actual deferred request and stop consumer with the real power bridge and mocked MMIO. Identical repetition stays pending without a fault; conflicting values stay suppressed without overwriting the request; running DDI prevents clock removal. Physical disable timing remains outside the model |
| `compat_producer.py` | Immutable ABI3 binding and port modes from the exact donor/Compat contract. Legacy ABI3 rejects a nonzero Alt mask | Real WEX bind, port state, direct HAL mode and both HPD dispatchers. A mixed eDP/TC board retains its panel path when a TC hook is absent and uses the same pinned provider after the TC path becomes available. A pre-Alt provider gets the representable subset. Complete Compat is executed. Native state/HPD leaves, hook installation and hardware are boundaries |
| `display13_tiling.py` | Shared IRQ/power/clock and multi-output retirement precede native startup. The firmware transcoder identifies the boot output | Actual start prelude, provider properties and deferred boot selector. A missing TC hook permits eDP boot and blocks fixed TC boot before TC capture; restoring it reaches the existing handoff. A missing DP Alt boot capability still rejects an active Alt GOP. The supplied capability permits preparation. Readout, final boot-memory preparation and native start are boundary models |
| `display13_alt_boot`, `display13_alt_boot_native` | A single pipe A SST on an owned DP Alt port must keep its PHY through transfer. Refuse failed setup before attaching a boot path, return only unused Mode references before transfer, and abort both SST branches on loss during receiver comparison. | Production bootstrap and deferred preparation, power, TC, memory, workloop, resource and first mode adapters with modeled PCI, MMIO, IRQ delivery, AUX and IOKit. The native variant checks the fixed donor, runs the route installers with RAM jumps, executes boot selection and the base mode store, and follows the patched comparator and caller branches to their first destinations. The comparator result, initial plane programming, notifications and GPU allocation are modeled here. The native offline replay below also covers two active pipes. See the separate handoff and resource replays for native bodies. Physical output and acceleration require hardware. |
| Display13 boot link depth (`display13_linear_dp.cpp`, `display13_fb_memory.cpp`, `display13_boot.cpp`) | Linux v6.12 `i915_reg.h` TRANS_DDI_BPC encodes 8/10/6/12 bpc as 0/1/2/3; lane width is a different field. The four-byte RGB plane does not require an 8-bpc output link | Actual source readout, plane conversion, GGTT backing inspector and multi-output parking retain the firmware depth. Reserved depths fail before writes/PTE reads; drift is refused. This preserves a firmware link, not HDR or native deep-color modeset support |
| `display13_boot_handoff.py`, `display13_training_frontend.py`, `display13_sst.py` | Fixed donor `resetSoftwareState` initializes Combo mode to 0 before `setPortMode`; exact physical config, access owner and TC modes remain required | Production setup-workloop -> SST selection -> boot AUX adoption -> port stop/re-enable, and training wrappers. Prequalified framebuffer memory and provider IRQ registration are boundaries. `display13_sst_native` checks producer bytes and replays existing native port operations; full native startup and physical link training are outside the model |
| Current eDP link rate (`display13_boot_handoff`, `display13_aux_native`, `tgl_boot_depth`) | [#20](https://github.com/b00t0x/WhateverXe/issues/20#issuecomment-6858884522) and [#236](https://github.com/b00t0x/WhateverXe/issues/236#issuecomment-7297259054) supply the selected-table HBR2 case. The fixed donor accepts `0x14` as 540 MHz and `0x0a` as 270 MHz. | The handoff publishes the matched rate to the partial plan and rejects the same table with a 270 MHz source. The AUX fixture installs the replacement addresses from the production route requests into the fixed donor, then executes its `getCurrentDisplayMode` and `GetStreamAccessAUX`. Registering the raw reader causes mode selection to fail. Controls check the adjacent bytes, raw AUX reads from other callers, PLL lock loss, selection drift, an unreadable entry and a rate with no legacy code. The fixture supplies the AUX leaves, PLL and receiver state, mode list, and RAM jumps that stand in for Lilu routing. AGDP policy execution and physical output require separate evidence. |
| `display13_boot_handoff_native`, `display13_boot_resource_native`, `dsi_aperture_adapter` | Same wired port, matching or incompatible stream. Same GPU base, initial linear or subsequent tiled owner. Partial last page must belong to the pool and BAR. | Workloop adoption, actual mode decision, donor comparator and plane setup, accelerator layout producer and destroy, exact-length descriptor and balanced references. `dsi_aperture_adapter_native` returns the actual stolen-pool slot with a peer slot active and a client still retaining the descriptor. AUX replies, allocation and register transitions are modeled. Physical panel and WindowServer output need separate evidence. |
| Display13 retained resources (`display13_shared_restore`) | A retained PW1 request can authorize using a live clock and buffers only after their actual enable and acknowledgement bits agree. | Exercises a stopped clock with PW1 still on, an active peer, a lost slice with its request dropped, retry, and healthy retained peers. PLL, PCODE, DBUF acknowledgements and the interrupt guard boundary are modeled. |
| Display13 retained RGB SST depth (`display13_boot_handoff`, original-input variant) | On a partial mode, the MSA on the wire and the next native color plan must both describe the surviving transport depth. Display13 PIPE_MISC encodes the output depth. | Exercises the firmware and subsequent native partial decisions, six through twelve bits per component, an already-correct live MSA with stale cached depth, delegated VSC signaling, and an unacknowledged write. The native variant executes the donor mode comparator. AUX and MMIO are modeled. |
| `display13_boot_handoff` and `display13_boot_handoff_native` | Native DSC teardown can skip the sink or ignore a failed write. The next plain eDP link needs decompression off before training. An unreadable DSC register permits writing zero only on a direct panel, with the source stopped and an AUX ACK. | Physical Combo-panel adoption owns the next stopped plain-link DSC check independently of fastset eligibility. Source expiry, config/lock/alignment loss, AUX failure, ownership loss and a port stopped before comparison retain that duty. With a qualified firmware CMTG A secondary and the source scanout and DSC blocks stopped, training may proceed if the receiver lacks DSC or a successful read of DPCD 0x160 confirms decompression off. The read tests include the #253 report and an off value with the passthrough bit set. Active decompression or unreadable enable retains the pending check without training or either DSC write path. Both write paths still require a completely stopped source. Losing the path during a successful read leaves the check pending, and restoring the association allows a read-only retry. A fresh post-stop capability read prevents optional DSC access on non-supporting sinks; unknown identity refuses training without writing. Native DSC training retains its own consumer and the plain-link duty. The full-mode decision reaches the production training wrapper. Native mode also replays the final connector dispatch in `hwSetMode`, patched `LightUpEDP`, `disableDisplay`, sink DSC writes, and the native port and Combo clock bodies through their production adapters. It checks failure before scanout, ordered shutdown, restored power reference counts and clock allocation, a live peer PLL, and retry through the scanout and brightness calls. The fixture models MMIO completion, power callback environment, AUX replies and electrical training. |
| `display13_clock_runtime.py` | Cold CDCLK has no live consumers; all powered planes/cursors/DSB/transcoders must be stopped under the display owner lock and IRQ guard. A caller-owned FB mutex must not wait for a potentially dependent workloop gate | Actual dual-clock dispatcher, IRQ guard and clock state machine with MMIO/mailbox/locks modeled. Gate contention, clock publication, no-write refusals and partial-write IRQ containment are checked. Active-clock success certificates and real scheduler races are outside this fixture |
| `display13_panel_runtime.py` | Fixed donor `LightUpEDP` powers the panel before clock setup/training. Linux `intel_pps.c` and CNP PWM use PCH rawclk, independent of CDCLK | Actual panel power/brightness wrappers run with CDCLK stopped or running, retain PG1 and owner/fault guards. Native mode replays patched `LightUpEDP` into the real power wrapper; clock/training leaves are mocked there. Physical PPS timing, brightness and panel link remain unqualified |
| `provider_binding.py` | Physical owner/ABI identity, immutable binding lifetime, port record ownership and semantic transport classification | Complete Compat translation unit; preserves physical ID/spoof and ABI1 history, pinning/idempotence and foreign/stale rejection. Replaces a mirrored capability truth table and tuple-bit rejection loop with consumer capability checks and named semantic violations/positive flag variation. Does not model arbitrary kernel scheduling |
| `profile_admission.py` | Physical PCI family classifications from Linux `i915_pciids.h`, supported Darwin families and documented opt-outs; fixed mobile identities also preserve prior selections | Executes the complete production selector using real `Profile` values; checks selected backend/driver and noaccel behavior. Does not qualify physical fuses or native start |
| `tgl_display_retention` | Native Display12 HWDC6 transitions on TGL and ADL-S/RPL-S | Compares the loaded donor clock table with nine reference-clock settings. Runs the production entry and exit wrappers with modeled PLL and buffer loss, the 200 µs lock timeout, PCODE ownership, prepare and final vote failures, retained state, a released power reference, nested and negative native reference counts, and an unasserted hardware permission. Physical wake and visible scanout require hardware. |
| `dp_training_interval_native` | DP receiver capability byte 0x0e, bits 6:0 (8b/10b training) | Executes the production patch installer and the donor's base/extended selection, stack spill/reload, interval store and setupPort delay arithmetic. Covers conflicting blocks, failed extended and later base reads, neighboring capability bits and rejection of an unexpected instruction site. AUX transactions are modeled. |
| `xelp_video_irq_native` | Gen11+ shared bank 1 DATA_VALID/W1C and locked snapshot (Linux v6.12 `intel_gt_irq.c`); fixed Big Sur donor symbols, event tables and class-enable mask writes | Compiles the full production host IRQ registrar, class enable/disable wrappers and bank owner. Drives the callbacks selected by registration and executes the fixed donor's `processInterrupts` and `serviceInterrupts` through to event consumers. Covers native fallback when neither retry source can be prepared, VCS masks 1/4/5 and bank peers, delayed/stalled/foreign identities, absent engines, ACK, quarantine and mask restoration. Both retry backends check exactly-once delayed delivery after reconnect, no new media work after admission closes during forcewake or native disable, and completion of an already acquired notification before native disable. Semantic faults include loss of the bank route and of retry scheduling after reconnect. The fixture models Lilu routing, native class enable/disable and bank 0 leaves, MMIO/clock, forcewake and IOKit scheduling/locking. Physical IRQs, GPU effects and kernel scheduling require hardware qualification. |
| `adlp_video_route_native` | TGL GT2 (48 EU) and ADL-P/U (64 EU), both 6 L3 banks, with VCS masks 1, 4 and 5; invalid fuse words and mismatched donor bytes | Uses the production GT readout, admission and patch installer with a bounded Lilu stand-in. Runs original x86 blocks from the media fuse load through enumeration, system/media selection, ring preparation, scheduler binding and EL descriptor stores into RAM. Allocation, interrupts, stamp retirement and hardware execution are outside this replay. |
| `gen12_resource_cases.hpp`, `adlp_resources.cpp`, `tgl_gt2_urb.py` | Positive resource capacities and Gen12 SSEU bit meanings; Intel TGL PRM Vol. 4 and Linux `intel_sseu.c` | Separate EU/DSS/L3 populations and position permutations; native URB stores use independent expected capacities, including eight native subslices. Unlisted encodings are not automatically negative specifications |
| `accelerator_resources.py` | Explicit capacities, forcewake ownership/readout prerequisites, resource failure visibility and refusal of native probe | Complete production profile selection, qualification, reporting and probe on the same object. Readout acquisition and other installers are explicit fixture prerequisites; their producers and the remainder of native start are outside this check |
| `host_publication.py` | Loader callback deadline, actual consumer dependency roles, IOSurface getter fields and consumer-specific use | Production host dispatch plus real surface ABI setter. Includes missing notifications, long valid lists, caller read windows and independent getter corruption. Other installers and symbol lookup are modeled boundaries |
| `display13_power_dispatch.py` | Fixed framebuffer donor `c004fc1a`: Sleep exit owns DidWake, Wake entry owns DidPowerOn, Doze exit has no DidWake | Production native power wrapper, ownership check and common notifier together; every subscriber state/order without DSI. Hardware restore and donor leaves are modeled, not a kernel scheduler |
| `display13_wake_notifications.py` | The same donor notification ownership, subscriber paging activation, retry and reference balance | Direct notifier behavior. Its no-DSI case alone is not proof of production reachability |
| `dsi_update_dispatch.py` | DSI wrapper serialization, real notification completion, delivered paging state and retry without a second panel restart | Executes the real wrapper and notifier together. Panel stop/resume and shared restore generation are boundary models; notification success without delivery remains incomplete |
| DSI framebuffer depth (`dsi_presentation.py`, `dsi_native_mode.py`, `dsi_apple_adapter.py`) | Fixed donor `validateModeDepth` maps indices 0/1 to four-byte RGB8/RGB10; `getPixelInformation` supplies independent component masks and native `configurePlane` selects the corresponding plane format | Production mode request through presentation, current-mode/pixel callbacks during allocation, depth-only changes, transformed source reallocation and failed-change rollback. Detailed validation and mode enumeration expose maximum depth index 1; panel timing stays RGB8. Native mode requires `--donor` to replay real pixel descriptors and plane configuration; memory/string, scaler/color and packet-submission leaves are mocked. Actual CoreDisplay selection, GPU conversion, MMIO latch and dithering require hardware validation |
| `framebuffer_common.py` | Common installation precedes backend/native start; incomplete installation prevents native start; repeated entry does not add trampolines | Executes installers/start gate, including partial failure. Source spelling or symbol occurrence counts are not used as behavior expectations |
| `display_contract_adapter.py` | Explicit fixture capabilities and route-specific missing operations | Dependency bookkeeping, not proof that every capability producer is connected. A new production field cannot be silently auto-enabled |
| `released_physical_admission.py`, `released_topology.py` | Immutable earlier release inputs and assertions | Retains earlier positive selections/caller behavior independently of the current table. Does not make earlier negative inputs permanently unsupported |
| `test_runner_contract.py` | Missing required work fails, all modes are visible, failure stops execution, results cannot be overwritten | Exercises the actual runner's registration, omissions and stage handling |
| AUX parent/observer replays | Reference ownership, inaccessible MMIO and memory-only telemetry retention, including quiet training | Old fixture declarations and qualification have been updated without changing the reference-balance expectation. Added PG telemetry is not required to occupy old record indices |
| DKL and outer-ring replays | Linux coefficient tables and Gen12 PIPE_CONTROL bit meanings, respectively | Actual donor code runs with boundary leaves. Outer-ring comparison uses original bytes as baseline, not a candidate with one bit cleared |

Compat's fixed donor identity is
`c004fc1ac9ee4157e2e12736f40fa6639bde025a279326beeb9dd48c9b445731`.
Its `FBMemMgr_Init` at `0x42e18` produces the 18-page DSB size, independently
of observed machines. Native start at `0x3f903..0x3f938` produces a 1/8 MiB
PTE window at BAR0+8 MiB and records its extent at controller+CEC. The DSB
caller at `0x4050f..0x40534` requires zero success and then maps the requested
GGTT subrange. Tests check every PTE and neighboring word, zeroed backing,
publication after validation, failure release and retry. The final complete
word belongs to a mapping; the donor's own off-by-one comparisons are not an
oracle overriding that memory extent contract.

Probe binding's 2/16/32 MiB variations test an honest map/manager pair, not new
native hardware support. Per-register read bounds determine probe readiness;
the observed 16 MiB map size is not a probe ABI requirement. The donor's nine
records and fixed class-layout offsets remain ABI guards. Generic Display12
register/DSB access remains separate from Display13 binding. Explicit-base
64-bit access preserves native manager dispatch for MMIO and direct stores for
other bases; the caller still owns the external allocation's actual extent.
The builder checks defined global symbols against the donor's eight retained
imports and the current/ABI1 WEX binding exports, as well as the existing bundle compatibility floor. Synthetic plist
unit cases alone do not establish loadability or full ABI correctness.

The resource fixture distinguishes a retained raw readout from a synthetic
encoding of a capacity. A patched driver field is not a physical fuse value.
Resource count formulas copied from the decoder are not acceptance oracles.
Sanitizers, explicit invalid-input checks and positive history remain separate
protections; removing a mirrored acceptance formula does not remove them.
The obsolete L3 data-bypass candidate check was removed: it required a policy
that is absent from current production. Unreferenced transmitter fixture copies
were also removed; current transmitter, mode, PHY-gating and AUX-lifetime replays
retain those active contracts. Neither deletion changes a runtime admission rule.

Useful primary references include
[Linux v6.12 SSEU](https://github.com/torvalds/linux/blob/v6.12/drivers/gpu/drm/i915/gt/intel_sseu.c)
and [PCI classifications](https://github.com/torvalds/linux/blob/v6.12/include/drm/i915_pciids.h).
These sources specify hardware facts, not Apple private ABI compatibility.

### Display13 deferred IRQ, GGTT resume and AUX backlight

`display13_irq_rearm` executes the production enable/disable/VBL wrappers and
real IRQ bank logic. The donor calls VBL after PIPECONF (0x49193/0x491ad).
Disabled pipes defer without permanent fault, then rearm on actual activation;
quiescing, blocked pipes and foreign owners cannot arm interrupts. Association
validation and kernel lock primitives are modeled leaves, not GPU IRQ timing.
Combo DP/HDMI, TC DP-alt, eDP plus external, and DSI plus external also resume
in two stages across pipes A/B/C. A later peer must preserve pending pipe/DSB
completions and peer masks; both native lock conventions execute. Replacing
incremental activation with a global rearm must fail at that external effect.
`display13_shared_restore` executes the actual shared restore wrapper and stopped
consumer checks. Power-well restore/publication are modeled leaves. Linux v6.12
`intel_dpt_configure` specifies GGTT selection. No engine enable may occur after
unreadable/failed GGTT readback or with active consumers; pending state survives.
Retry keeps the lost-power generation for normal and DSI transcoder bindings.
A retained, running engine accepts peer wake without reprogramming GGTT or
re-enabling the engine, even when a new GGTT transaction would fail.

`display13_panel_runtime` now covers VBT-selected VESA AUX, the PPS wrapper,
brightness/enable/disable callbacks and real PG/AUX leases. Native AUX replies
and serialization are modeled; `display13_aux` separately tests the transport.
The native mode executes `processDisplay13Panel` against the exact donor and
replays its generated period-call bridge in LightUpEDP, with the real outer
LightUpEDP wrapper and health result. It retains original-donor counterexamples,
checks partial installation/mismatched bytes, and restores a lost period on the
existing PWM path as well as exercising AUX. Common native panel installers
remain explicit prerequisites; patcher memory writes/routes and OS locks are
modeled. The test must not assemble a substitute period bridge.
Linux DRM eDP capability, byte ordering and PWMGEN bit count define the level
oracle. 8/16-bit sinks, AUX/pin enable, zero PWM availability, transaction failure,
foreign owner, power-off and restoration preserve normalized brightness without
writing absent PWM registers. `display13_panel` retains PWM-only callers and
adds AUX panel wiring for Combo A/B across Display13 families. Its former
PWM-absent rejection becomes a positive AUX-probe case; unknown VBT backlight
facts remain rejected. OLED-specific nits calibration and physical panel
brightness are not demonstrated by any CPU mode. Require these modes and the
native panel/AUX modes when changing this path.

Shared firmware identity checks also run inline/external capture and cached facts
for TGL, ADL/RPL-S, ADL/RPL-P and ADL-N. Consumers follow their physical mapping:
TGL internal eDP stays on the native panel route, and ADL-S HDMI-B is TC1 rather
than Combo-B. Optional panel damage must preserve external HDMI wiring. The
ADL/RPL-S PWM replay preserves level/polarity and native non-panel delegation;
entering a Display13 helper in that fixture fails. These are CPU routing and
lifecycle protections, not new Display12 AUX support or hardware qualification.

For non-eDP regression isolation, `display13_panel_runtime_native` additionally
calls the real eDP installer with DP-only, HDMI-only and DSI-plus-external wiring
while stale panel firmware facts remain present. Neither donor bytes nor common
panel hook setup may change. Removing the non-eDP guard must fail at this no-write
boundary. The existing Display13 PWM branch also makes no AUX calls and preserves
the modeled sink. `profile_admission` and `framebuffer_common[_native]` separately
protect Display12 backend selection and installation dispatch; their combination
is not a full kernel startup replay.
