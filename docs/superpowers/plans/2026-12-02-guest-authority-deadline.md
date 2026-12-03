# Guest execution authority deadline

Bind a signed execution deadline to the earliest existing native task-lease,
current exact operator approval, optional frozen run deadline and fixed command
timeout. Derive from native records and recheck at dispatch claim and every I/O
authority fence. A renewal cannot widen an already signed deadline. Delivery
expiry remains separate and cannot exceed execution expiry.

Reuse the existing command envelope, journal, executor, monotonic command budget
and systemd RuntimeMaxSec. Preserve old signed history by omitting a missing new
field, but refuse execution without a signed deadline. Convert the verified UTC
deadline to a conservative monotonic cap before setup/claims; never restart the
budget per invocation. Kernel runtime receives only the remaining floored budget.
No runner/service registration, lease renewal, new authority or activation.

- [x] Reproduce missing native bound and missing guest runtime bound in tests.
- [x] Extend signed contract with optional, omitted legacy field; wire real host
      dispatch to require exact native deadline and reject later shortening.
- [x] Require deadline at authenticated guest bridge and executor; cap whole
      command, setup/claim and every unit using existing runtime controls.
- [x] Verify native lease/approval bounds, shortening/renewal, signing/legacy
      history, tamper, expiration during setup, and shared multi-invocation budget.
- [x] Focused backend/Ruff and retained identical frontend evidence; independent
      review. Reproduced and repaired partial launch delay exceeding kernel bound.
- [ ] Publish reviewed candidate and continue CI/physical-host prerequisite queue.

Host/guest trusted clock coherence and immediate host VM stop/revocation still
require protected service/lifecycle composition and real host acceptance. Do not
claim a signed timeout replaces emergency stop or makes deployment ready.
