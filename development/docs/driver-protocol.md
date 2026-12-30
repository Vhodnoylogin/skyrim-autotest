# Physical driver protocol v2

The MO2 VR core includes the x64 adapter, driver manifest and default settings.
`vrFileDriver` reports the installed binary hash, protocol version and bundle digest.
A managed run checks the files before queue admission, stages them under the
registered runtime and rechecks the staged files before SKSE dispatch. Cleanup
restores the original driver, signature and settings.

The standalone developer kit builds the adapter from pinned sources.
A frozen platform using protocol v1 must keep its matching binary and
client. A source update does not upgrade an installed platform.

The ASCII frame starts with `SKYRIM_AUTOTEST 2`, then owner token, sequence,
Windows boot tick milliseconds, lease milliseconds and command token. Both
tokens are 32 lowercase hex characters. Sequence is positive and below 2^63;
lease is 1..5000 ms. Three poses follow (position XYZ metres and unit quaternion
WXYZ); each controller additionally has unsigned 64-bit pressed/touched masks
and ten axes in [-1,1]. Extra fields and frames over 8192 bytes are rejected.

Publication uses atomic replacement. Repeated sequence, stale/future publication,
and a competing owner during an active lease cannot renew input. Expiry uses a
driver-local steady clock and releases buttons/axes while retaining the last
pose. Prior-owner sequence high-water marks remain for ten seconds, longer than
the maximum frame lease; the bounded owner table fails closed at capacity.
The publisher preserves sequence across guardian recovery by reading the last
atomic frame for the same owner. System date changes cannot extend a lease.
An active session command has an absolute boot-clock deadline computed before
the first publication. Each active publication and heartbeat refresh uses the
smaller of five seconds and its remaining time. The next driver poll applies
neutral input after expiry. Dispatch and poll timing still bound the precision
of short pulses.

`ack.txt` starts with `SKYRIM_AUTOTEST_ACK 2`, followed by driver PID and creation
FILETIME joined by a hyphen, owner, sequence, command, ACK boot tick, validity-end
boot tick, updated-role mask, error-role mask and expiry flag. HMD/left/right
roles use bits 0/1/2. The client retains raw ACK bytes in the driver step log,
requires the exact owned VR process, matching owner and command, the selected
publication's exact sequence and lease expiry, and an ACK tick inside that
publication's current lease. It also requires all three roles and zero errors.
Unsupported requested components set an error rather than produce a full ACK.
This adapter supports pressed bits 0..7,32,33, touched bit32 and axes0..2.
The owned server identity is the active `vrserver.exe` from the session custody
ledger. Status pairs the observed ACK with the exact publication read under
the session lock. The managed VR probes accept an acknowledgement of a refreshed
publication only within the same owner and command, then require a separate
acknowledgement for the explicit neutral release.

ACK means pose submission and successful OpenVR component updates. It proves
neither Skyrim consumption nor a physical grab/contact. `published` and
`acknowledgedByDriver` are separate fields; an immediate publication response
may precede the asynchronous ACK. Poll driver status with the existing bounded
read-only scenario mechanism, then assert the resulting world/subject state.

The native harness covers monotonic expiry, repeat/partial reads, stale/future
frames, owner exclusion/replay, parsing and ACK identity/components. It checks
that an unsupported touch sets the error bit and leaves the role unacknowledged.
See [the native build instructions](native-dependencies.md) to run it in isolation.
In-game verification of the 0.7.0 candidate remains pending.
