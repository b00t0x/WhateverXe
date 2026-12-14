# WhateverXe

This repository owns WhateverXe, AppleIntelTGLCompat, their shared contracts and
standalone CPU tests. When adding or changing a guard, identify what must match. Check
the exact file identity for a pinned donor and the actual resource and owner
for a hardware access. At a loaded instruction site, verify the instructions
and ABI the operation requires. If it depends on a specific callee, admit
relocations that resolve to that callee and reject a different or unverifiable
target. Keep refactoring separate from adding support for new hardware.

## Next-release development

Use the current tip of `codex/next-release` as the base for next-release task
branches. Create a separate task branch/worktree; keep the shared integration
checkout available for accepted changes. Before continuing an older task branch,
bring in the current common base while preserving that task's work and history.
Retain its test contracts and maintenance rules when resolving conflicts.
Promoting a change to this base is distinct from release or hardware qualification.
Temporary live-observation code and generated assets do not belong in the base.

## Documentation

README is the user-facing entry point: purpose, current compatibility, required
components, configuration links, build instructions and license. Update those
sections when user-visible behavior changes; do not append implementation or
per-machine test history after each change.
Keep README.md and README_ja.md synchronized in the same change, including
requirements, compatibility, links and examples. Do not add personal names or
private identifying information to user documentation without explicit consent.

Keep setup essentials prominent in both READMEs. Do not append hardware internals,
diagnostic boot arguments or per-change validation details. MIPI DSI needs only
its user-facing scope and limitations in README. Consolidate common regression
coverage and describe only configuration-specific differences in the table.
Preserve concise GPU-family lists grouped as hardware-tested, expected but untested,
further implementation required, and no support planned. Reference a distant table
by its section link rather than saying "below".
Do not add migration instructions for unreleased internal revisions.
Public docs describe current settings and requirements. Keep
investigation notes, implementation diaries, internal diagnostic layouts,
experimental procedures and live machine evidence in the maintainer's private
project documentation, outside this repository. Do not link public instructions
to private files or require access to private history to use or test the source.
Source attribution, licenses and reproducible test fixtures remain here.
Keep release notes in CHANGELOG.md under an exact version heading. Release CI
extracts that section; do not maintain a separate release-note template.

README describes the current state, not release-by-release changes. Recommend
latest component releases instead of accumulating per-version dependency tables.
Use GPU family names rather than internal display-generation labels in README
prose. CHANGELOG describes the affected behavior and OS range; applications used
for validation are not the scope of a general fix. Credit reference repositories
when their work informed a change.

## Build and test

Before implementation or test changes, read and apply the
[contract maintenance rules](tests/README.md#maintaining-test-contracts).

**Plan the comparison.** Separate the reported observation, proposed cause
and intended result. Record the baseline, existing uses to preserve and
observations that would change the decision. When explanations imply
different fixes, choose a comparison that distinguishes them. Reuse earlier
measurements and check relevant reports and callers before assigning the
fault to a particular configuration.
Trace the affected consumer result to the production decision. Clarify units,
numbering or ownership on the changed path wherever ambiguity could lead a
later change to alter the wrong behavior.
Before adding a dependency or failure condition at a shared entry, identify
which operation needs it. If another caller or use of the same entry worked
without that operation, use it to check the old path, including side effects
from loading the dependency.

**Investigate and confirm the fix during implementation.** Keep trials on
the task branch. Use focused reproductions, working controls and direct
regression checks. Use diagnostic builds and real hardware as needed to
distinguish causes and confirm the fix. Once the normal candidate commit,
artifacts and supporting evidence are fixed, run the full applicable
automated suite.

**Review the fixed candidate.** Before broader hardware regression, conduct
one independent technical review in a fresh desktop session with no inherited
conversation history. Skip any separate pre-handoff review. Give the reviewer
the goal, acceptance criteria, base, candidate, replay inputs and instructions.
Have them choose and run their own counterexamples. Keep the checks and
results auditable in the desktop session. Record who found each issue,
how to reproduce it and what remains open.

For corrections, reproduce the finding and verify the fix with focused
checks. Repeat the full applicable suite on the revised normal candidate.
Give the same reviewer the original criteria, both candidates and the
response to each finding. The author and reviewer reassess changed
assumptions and affected paths, including previously working uses.
Choose evidence that distinguishes a complete fix from a partial one.
Reuse matching evidence for unaffected criteria.

**Verify and decide.** After technical clearance, run broader hardware
regression where applicable. Verify the loaded components against the
reviewed artifacts. The coordinator checks the results against the original
criteria and decides adoption without another full review if the candidate,
scope and evidence supporting clearance still match. Record the decision
and remaining limits. Independently review and qualify the integrated
release candidate, including unchanged components.

Use independent expectations, preserve valid admission and test production
entry-to-consumer behavior. A target excluded from one handler must reach
another correct WEX handler or native behavior with an explicit compatibility
basis. Unobserved hardware alone is not a rejection reason.
When a test fails, compare both the model and production behavior against that
contract before changing either. Do not change expectations merely to pass.
For test removal, identify where each useful protection remains or document
why the requirement was wrong or retired. Update mode registration and test
documentation with changes; require the modes needed by the affected contract.
Report tested boundaries and omissions before counts. Default CI success does
not establish optional original-input execution, full functionality or hardware
qualification. Apply these rules to existing tests as well as new tests.

Build with `python3 tools/build.py`; run CPU tests with `python3 tools/test.py`.
The builder checks each generated Compat plist, including both DEBUG and RELEASE
in CI. Existing output can be checked with `python3 tools/check_compat_version.py`
and its build directory. Compat's release version and oldest compatible ABI are independent;
do not raise the compatibility floor during an ordinary version bump. An ABI
break requires coordinated Graphics client updates and final-pkg validation.
Lilu.kext and MacKernelSDK are local ignored dependencies. Optional native replay
requires the exact Apple drivers accepted by the tests. Do not commit generated
payloads, Apple driver files, credentials or local machine state.
