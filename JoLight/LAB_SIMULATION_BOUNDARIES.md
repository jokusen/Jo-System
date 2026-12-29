# VisionLab: simulated fixture boundaries

These existing VisionLab components are published together for device-free
testing. They do **not** establish physical safety, hardware authorization,
a verified rig, a hardware lock, or operational readiness.

- `lab_hardware_authorization.py`: in-memory, time-limited test session
  binding (build/configuration, synthetic fixture and camera identities,
  action scope), one-shot power-on intent, revocation and blackout epoch.
  Callbacks and snapshots are supplied test inputs, not trusted evidence.
  There is no remote or persisted grant and no device I/O.
- `lab_spotone_boundary.py`: an exclusive simulated first-fixture dispatcher
  using the existing exact `NullOutput` implementation, bounded channel
  values and a latched dark frame preserving the last simulated position.
  It cannot use a real output backend.
- `lab_four_fixture_frame.py`: compile a frame candidate from a caller's
  explicit synthetic patch, containing one each of SpotOne 11, WashQ 14,
  Crown FX 22, Superfly 5 and manual-only HZ-200 on universe 1. The supplied
  reference's provenance is not verified. Only the SpotOne color/dimmer
  can change; moving-head positions are held and other emissions are zeroed.
  This is a byte-array preview, not a physical blackout or output command.

A separate physical acceptance process would need to verify the real
fixture mode, channel meanings, ownership, local evidence and independent
emergency-stop route. Do not send these preview frames to physical equipment.
No private rig addresses, device IDs or configuration are included. The
tests use fabricated identities, references and layouts.

## Offline verification

From the repository root:

```sh
python3 -B -m unittest discover -s tests -p test_lab_hardware_authorization.py
python3 -B -m unittest discover -s tests -p test_lab_spotone_boundary.py
python3 -B -m unittest discover -s tests -p test_lab_four_fixture_frame.py
```

All three modules reuse the existing public fixture profiles and in-memory
output, with no network service, camera, bridge, serial port or lamp required.
