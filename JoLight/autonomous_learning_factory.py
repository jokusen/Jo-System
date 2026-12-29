from __future__ import annotations

from pathlib import Path

from .autonomous_learning import AutonomousLearningExecutor
from .autonomous_learning_planner import plan_learning
from .fixture_research_integration import semantic_steps
from .learning_metadata import learning_fixture_identity, learning_profile_fingerprint
from .outputs import NullOutput
from .passive_learning_research import CalCamResearchSampleProvider, PassiveLearningResearchBridge


def build_autonomous_learning_executor(
    patch,
    camera_provider,
    *,
    knowledge_path: str | Path,
    audit_path: str | Path,
    run_id: str,
    software_provenance: str,
    dependency_overrides: dict[int, int] | None = None,
) -> AutonomousLearningExecutor:
    """Build the existing autonomous-learning graph without any GUI dependency."""
    identity = learning_fixture_identity(patch.profile, patch.stable_instance_id)
    samples = CalCamResearchSampleProvider(camera_provider)
    bridge = PassiveLearningResearchBridge(
        identity,
        camera_provider,
        samples,
        knowledge_path,
        profile_fingerprint=learning_profile_fingerprint(patch.profile),
        run_id=run_id,
    )
    steps = semantic_steps(identity)
    plan = plan_learning(identity, bridge.knowledge, steps)
    initial_capabilities = {probe.step.capability for probe in plan.probes}
    replan_steps = tuple(
        step for step in steps
        if step.capability in initial_capabilities
    )
    replan_ceiling = len({step.step_id for step in replan_steps})
    return AutonomousLearningExecutor(
        plan,
        NullOutput(),
        bridge if camera_provider is not None else None,
        bridge.research,
        bridge.persist_candidate,
        audit_path,
        software_provenance=software_provenance,
        replan_provider=lambda: bridge.replan(replan_steps),
        max_total_probes=max(1, replan_ceiling),
        cleanup=samples.restore_auto,
        dependency_overrides=dependency_overrides,
    )
