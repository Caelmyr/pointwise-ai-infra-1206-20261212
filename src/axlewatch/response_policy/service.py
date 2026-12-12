"""Baseline complete-plan policy."""
from hashlib import sha256

from axlewatch.paired_analysis import DiagnosisReport

from .contracts import PlanAction, ResponsePlan


def plan_complete_response(
    report: DiagnosisReport,
    rule_version: int,
) -> ResponsePlan:
    """Issue a complete axle plan only when every expected retest exists."""
    actions = []
    if report.complete:
        for target in report.targets:
            diagnosis = report.diagnoses[target]
            if diagnosis.state == "bearing-hot":
                actions.append(PlanAction(
                    target,
                    "axle-speed-limit",
                    60,
                    "independent-retest-above-hot-threshold",
                ))
            elif diagnosis.state == "sensor-drift":
                actions.append(PlanAction(
                    target,
                    "calibration",
                    None,
                    "paired-residual-identifies-sensor-drift",
                ))
    active = report.complete
    return ResponsePlan(
        mode="complete" if active else "withheld",
        active=active,
        actions=tuple(actions) if active else (),
        blind=report.uncertain,
        diagnosis_digest=report.digest(),
        policy_version=report.policy.version,
        rule_version=rule_version,
        section_limit=None,
    )


def plan_digest(plan: ResponsePlan) -> str:
    return plan.digest()


def action_summary(plan: ResponsePlan) -> dict[str, object]:
    kinds: dict[str, int] = {}
    for action in plan.actions:
        kinds[action.kind] = kinds.get(action.kind, 0) + 1
    return {
        "active": plan.active,
        "mode": plan.mode,
        "action_count": len(plan.actions),
        "by_kind": dict(sorted(kinds.items())),
        "blind": list(plan.blind),
        "section_limit": plan.section_limit,
    }


def plan_signature(plan: ResponsePlan) -> str:
    text = "|".join(
        f"{action.target}:{action.kind}:{action.speed_limit}"
        for action in plan.actions
    )
    return sha256(text.encode("utf-8")).hexdigest()


def rule_compatible(plan: ResponsePlan, current_rule_version: int) -> bool:
    return plan.rule_version == current_rule_version


def action_for(plan: ResponsePlan, target: str) -> PlanAction | None:
    return next((action for action in plan.actions if action.target == target), None)


def normal_targets(plan: ResponsePlan, targets: tuple[str, ...]) -> tuple[str, ...]:
    planned = {action.target for action in plan.actions}
    return tuple(target for target in targets if target not in planned)


def hottest_limit(plan: ResponsePlan) -> int | None:
    limits = [
        action.speed_limit for action in plan.actions
        if action.speed_limit is not None
    ]
    return min(limits) if limits else None


def is_withheld(plan: ResponsePlan) -> bool:
    return plan.mode == "withheld" or not plan.active


def plan_record(plan: ResponsePlan) -> dict[str, object]:
    return {
        "mode": plan.mode,
        "active": plan.active,
        "rule_version": plan.rule_version,
        "digest": plan.digest(),
        "signature": plan_signature(plan),
        "action_count": len(plan.actions),
        "blind": list(plan.blind),
    }
