# Native source capsule handoff

`NativeValidationTransfer` connects existing protected native Git inspection and
validation journals to the existing immutable source payload/media implementation.
It requires the original `ValidationJournalService` and identical native state
reader bound to the same app/workspace service. No instance is registered by the
application, and it provides no public import or execution endpoint.

The composer acknowledges current exact validation authority, resolves the native
command and workspace root from protected configuration, and inspects through
`NativeValidationStateReader`. While original source/metadata/creation pins remain
held, it matches actual owner/attempt and CodeState to the approved validation
plan and derives every capsule file from the complete current native inventory.
The caller cannot select a different root, command, path subset, mode or hash.
Existing capsule limits/path restrictions refuse unsupported inventories rather
than silently truncating them.

The original immutable journal intent digest binds the capsule, including when
the journal has already advanced. The current journal remains acknowledged for
live authority checks. This preserves the existing native delivery contract and
keeps unchanged source capsules stable across journal progress.

The existing source exporter reopens exact bytes through pinned ancestry and
checks all lengths/hashes/modes. Original native guards remain live during
capture and sealing; current source, approval, lease/attempt, stop and checkpoint
authority are re-fenced before any immutable data is returned. No VM, filesystem
mount or external transfer occurs. The returned payload can enter the existing
nonbootable optical media codec and durable media delivery flow.

A capsule still has `execution_authorized=false`; payload bytes or a matching hash
cannot authorize execution. Protected channel enrollment, original native VM
allocation/start/service composition and actual containment/interruption/cleanup
acceptance remain prerequisites. The separate host-native integrity receipt and
authenticated guest result consumer retain their existing boundaries.

The native freezer now embeds the exact approved `ExecutionPlan` in its capsule.
The optional field is omitted for historical capsules, preserving their hashes.
It is data covered by the capsule digest; it does not grant execution authority.

`receive_guest_execution_context` authenticates the existing host command and
checks protected local enrollment, VM and boot identities before parsing media.
The existing single-file optical codec and bounded canonical payload parser
then check the independently signed capsule digest, embedded plan, fixed current
invocations and every source byte. Legacy capsules remain readable but cannot
supply this execution bootstrap. `media.py` is part of the protected code fingerprint.

`execute_source_media_command` connects that context to the existing restricted
executor and authenticated result collector. It imports only into the executor's
protected fixed source root; media cannot select a path or command. An empty
provisioned root is imported once. An existing tree must pass exact read-only
ownership, mode, inventory and content verification. The executor repeats this
native verification before and after execution. The original signed execution
deadline remains in force throughout import and execution.

Deterministic command/media/receipt fixtures validate this composition. Linux CI
additionally exercises real read-only file verification, including extra files,
mode changes, changed content and symlinks. Those primitive tests do not establish
root-service, systemd, VM interruption or physical-host acceptance. Protected key
provisioning, boot identity, service enrollment and host watchdog composition
remain required; no production service or execution activation is added here.
