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
