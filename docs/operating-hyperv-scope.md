# Operating policy scope for Hyper-V validation

An operator can bind an approved source-validation policy to one enrolled VM. The exact policy includes `hyper_v.vm_id`, the provisioning digest and a maximum ISO image size. The independently signed artifact readback supplies the host identity and enrollment digest. The provisioning digest includes the native resource and isolation limits.

Source staging checks the scope before it creates the protected allocation. The native delivery journal checks it for assignment and attachment, and controller preflight checks the original enrolled VM before a boot. These checks reuse the live source decision and its exact queue, runtime grant, current lease, and policy expiry and revocation. They do not issue an independent maintenance approval. Stop, recovery, and settlement continue to use the original native maintenance service and watchdog.

The existing installation procedure must still prepare and independently verify a matching service disk and protected activation record. The controller requires its existing attachment intent, native checks, acknowledged stop intent and boot claim. Installing a policy alone cannot assign a disk, start a VM or attest to guest validation.
