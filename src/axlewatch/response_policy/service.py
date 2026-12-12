"""Safety-response planning for axle diagnoses."""
from hashlib import sha256

from axlewatch.paired_analysis import DiagnosisReport

from .contracts import PlanAction, ResponsePlan


# Fixed response-rule constants. These are part of the safety scheme and are
# bound into every plan so a plan can be audited against its rule version.
AXLE_HOT_LIMIT_KMH = 60
SECTION_CONSERVATIVE_LIMIT_KMH = 80

KIND_CALIBRATION = "calibration"
KIND_AXLE_SPEED_LIMIT = "axle-speed-limit"
KIND_INSPECTION_STOP = "inspection-stop"
KIND_SECTION_SPEED_LIMIT = "section-speed-limit"
KIND_PRIORITY_RETEST = "priority-retest"

STRATEGY_COMPLETE = "complete"
STRATEGY_PER_AXLE = "per-axle"
STRATEGY_SECTION_CONSERVATIVE = "section-conservative"

PER_AXLE_RULE_VERSION = "per-axle-v1"
SECTION_RULE_VERSION = "section-conservative-v1"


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
                    KIND_AXLE_SPEED_LIMIT,
                    AXLE_HOT_LIMIT_KMH,
                    "independent-retest-above-hot-threshold",
                ))
            elif diagnosis.state == "sensor-drift":
                actions.append(PlanAction(
                    target,
                    KIND_CALIBRATION,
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
        strategy=STRATEGY_COMPLETE,
    )


def _per_axle_action(target: str, state: str) -> PlanAction | None:
    """Map one diagnosed target to its targeted response action.

    Blind/unstable targets receive an inspection-and-stop order: the axle is
    held for inspection and can never be silently auto-released by this policy.
    Verified normal targets receive no order and keep running.
    """
    if state == "bearing-hot":
        return PlanAction(
            target,
            KIND_AXLE_SPEED_LIMIT,
            AXLE_HOT_LIMIT_KMH,
            "independent-retest-above-hot-threshold",
        )
    if state == "sensor-drift":
        return PlanAction(
            target,
            KIND_CALIBRATION,
            None,
            "paired-residual-identifies-sensor-drift",
        )
    if state in {"insufficient-retest", "unstable-retest"}:
        return PlanAction(
            target,
            KIND_INSPECTION_STOP,
            None,
            f"blind-interval-{state}-requires-inspection-and-stop",
        )
    return None


def plan_per_axle_response(
    report: DiagnosisReport,
    rule_version: int,
    strategy_version: str = PER_AXLE_RULE_VERSION,
) -> ResponsePlan:
    """Selected strategy: one targeted action per axle, including blind axles.

    Unlike the all-or-nothing complete plan, this policy is executable while a
    local blind zone exists: known drift/hot axles get their bounded orders and
    the blind axle gets an inspection-stop. Once every target is diagnosed the
    plan mode becomes ``per-axle`` (the blind stop is replaced by the
    diagnosis-derived order in a new generation).
    """
    actions: list[PlanAction] = []
    for target in report.targets:
        action = _per_axle_action(target, report.diagnoses[target].state)
        if action is not None:
            actions.append(action)
    blind = report.uncertain
    mode = "per-axle-blind" if blind else "per-axle"
    return ResponsePlan(
        mode=mode,
        active=True,
        actions=tuple(actions),
        blind=blind,
        diagnosis_digest=report.digest(),
        policy_version=strategy_version,
        rule_version=rule_version,
        section_limit=None,
        strategy=STRATEGY_PER_AXLE,
    )


def plan_section_conservative_response(
    report: DiagnosisReport,
    rule_version: int,
    section_id: str,
    strategy_version: str = SECTION_RULE_VERSION,
) -> ResponsePlan:
    """Alternative strategy (not the selected delivery chain).

    A section-wide 80 km/h temporary limit is materialised as one
    ``section-speed-limit`` action per registered target so every order keeps
    exact train/axle scope and a bound sensor revision. The stricter K41/ax2
    60 km/h axle order is always emitted alongside it; effective speed is the
    per-target minimum, so the 80 section limit can never lift the 60 axle
    limit. Blind targets additionally receive a priority-retest order.
    """
    if not section_id.strip():
        raise ValueError("section id is required for the section strategy")
    actions: list[PlanAction] = [
        PlanAction(
            target,
            KIND_SECTION_SPEED_LIMIT,
            SECTION_CONSERVATIVE_LIMIT_KMH,
            "section-conservative-temporary-limit",
        )
        for target in report.targets
    ]
    for target in report.targets:
        state = report.diagnoses[target].state
        if state == "bearing-hot":
            actions.append(PlanAction(
                target,
                KIND_AXLE_SPEED_LIMIT,
                AXLE_HOT_LIMIT_KMH,
                "independent-retest-above-hot-threshold",
            ))
        elif state == "sensor-drift":
            actions.append(PlanAction(
                target,
                KIND_CALIBRATION,
                None,
                "paired-residual-identifies-sensor-drift",
            ))
        elif state in {"insufficient-retest", "unstable-retest"}:
            actions.append(PlanAction(
                target,
                KIND_PRIORITY_RETEST,
                None,
                f"blind-interval-{state}-requires-priority-retest",
            ))
    return ResponsePlan(
        mode="section-conservative-blind" if report.uncertain else "section-conservative",
        active=True,
        actions=tuple(actions),
        blind=report.uncertain,
        diagnosis_digest=report.digest(),
        policy_version=strategy_version,
        rule_version=rule_version,
        section_limit=SECTION_CONSERVATIVE_LIMIT_KMH,
        strategy=STRATEGY_SECTION_CONSERVATIVE,
    )


def effective_speed_limits(plan: ResponsePlan) -> dict[str, int]:
    """Strictest numeric speed bound per target in a plan.

    Every section-wide limit is materialised as a ``section-speed-limit``
    action per registered target, so taking the minimum across a target's
    actions guarantees a 60 km/h axle order beats an 80 km/h section order.
    """
    limits: dict[str, int] = {}
    for action in plan.actions:
        if action.speed_limit is None:
            continue
        current = limits.get(action.target)
        if current is None or action.speed_limit < current:
            limits[action.target] = action.speed_limit
    return limits


def plan_digest(plan: ResponsePlan) -> str:
    return plan.digest()


def action_summary(plan: ResponsePlan) -> dict[str, object]:
    kinds: dict[str, int] = {}
    for action in plan.actions:
        kinds[action.kind] = kinds.get(action.kind, 0) + 1
    return {
        "active": plan.active,
        "mode": plan.mode,
        "strategy": plan.strategy,
        "action_count": len(plan.actions),
        "by_kind": dict(sorted(kinds.items())),
        "blind": list(plan.blind),
        "section_limit": plan.section_limit,
        "effective_speed_limits": effective_speed_limits(plan),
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


def actions_for_kind(plan: ResponsePlan, kind: str) -> tuple[PlanAction, ...]:
    return tuple(action for action in plan.actions if action.kind == kind)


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
        "strategy": plan.strategy,
        "rule_version": plan.rule_version,
        "digest": plan.digest(),
        "signature": plan_signature(plan),
        "action_count": len(plan.actions),
        "blind": list(plan.blind),
        "effective_speed_limits": effective_speed_limits(plan),
    }
