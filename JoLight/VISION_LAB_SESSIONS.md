# VisionLab: private session persistence

`VisionLabSessions` connects the original VisionLab learning and fixture
research callbacks to the existing public `VisionStore` and archive writers.
Supply an existing private root explicitly, and keep the same session owner
and plan for that run. It is not a new job queue or a hardware controller.

- Start with a `LongLearningPlan` and an explicitly selected camera, then
  advance the plan with an explicit clock and checkpoint it after choosing
  the active fixture. Use `persist_calibration_result(sessions, plan, result,
  now)` to retain the dataset row and, outside dataset-only mode, a linked
  candidate. A partial candidate write is reported and not blindly retried.
- Record full-frame locator samples with the actual source ROI. Still-image
  triplets are optional, private, bounded and disabled by default; their
  status is separate from the metric sample and candidate history.
  Recognition hints are historical candidates scoped to the selected camera.
- Research pause checkpoints and resume readback are limited to the same
  in-process writer. Resume verifies the exact previously recorded bytes;
  no old directory is opened automatically. A resumed research state still
  requires fresh validation before any physical experiment.
- Finish a learning run only with a terminal plan. Abandonment releases
  the session owner without writing a false completion record. Use the
  existing archive inspection tools to diagnose unfinished runs.

The adapter does not authorize or send DMX/Hue commands, move fixtures,
promote model candidates, record video, or auto-start the mobile service.
The full original VisionLab window still requires integration with these
explicit actions. Local tests use synthetic observations and images only.
