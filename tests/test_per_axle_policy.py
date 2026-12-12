"""Tests for the selected per-axle blind-zone response strategy."""
from decimal import Decimal
import unittest

from axlewatch.paired_analysis import AnalysisPolicy, analyze_pairs
from axlewatch.response_policy import (
    KIND_AXLE_SPEED_LIMIT,
    KIND_CALIBRATION,
    KIND_INSPECTION_STOP,
    KIND_PRIORITY_RETEST,
    KIND_SECTION_SPEED_LIMIT,
    STRATEGY_PER_AXLE,
    STRATEGY_SECTION_CONSERVATIVE,
    effective_speed_limits,
    plan_per_axle_response,
    plan_section_conservative_response,
)
from axlewatch.runlog_ingest import Measurement, parse_temperature
from axlewatch.sensor_catalog import AxleCatalog


CATALOG = AxleCatalog.from_mapping({"K27/ax1": 4, "K41/ax2": 4, "K58/ax3": 4})
POLICY = AnalysisPolicy(Decimal("85"), Decimal("5"), Decimal("1"))


def m(key, target, source, value, revision=4):
    train, axle = target.split("/")
    return Measurement(key, train, axle, source, Decimal(str(value)), revision)


def early_rows():
    """K27 drift, K41 hot, K58 primary-only blind."""
    return [
        m("k27p1", "K27/ax1", "primary", "86"),
        m("k27p2", "K27/ax1", "primary", "87"),
        m("k27r1", "K27/ax1", "retest", "78"),
        m("k27r2", "K27/ax1", "retest", "78"),
        m("k41p1", "K41/ax2", "primary", "93"),
        m("k41p2", "K41/ax2", "primary", "94"),
        m("k41r1", "K41/ax2", "retest", "93"),
        m("k41r2", "K41/ax2", "retest", "94"),
        m("k58p1", "K58/ax3", "primary", "91"),
        m("k58p2", "K58/ax3", "primary", "92"),
    ]


def supplement_k58():
    return [
        Measurement("k58r1", "K58", "ax3", "retest", Decimal("81"), 4, 2),
        Measurement("k58r2", "K58", "ax3", "retest", Decimal("81"), 4, 2),
    ]


def diagnose(rows):
    return analyze_pairs(rows, CATALOG, POLICY)


def action_index(plan):
    return {(a.target, a.kind): a for a in plan.actions}


class TestPerAxleBlindPlan(unittest.TestCase):
    def test_blind_phase_issues_calibration_sixty_and_stop(self):
        plan = plan_per_axle_response(diagnose(early_rows()), rule_version=1)
        self.assertTrue(plan.active)
        self.assertEqual(plan.strategy, STRATEGY_PER_AXLE)
        self.assertEqual(plan.mode, "per-axle-blind")
        self.assertEqual(plan.blind, ("K58/ax3",))
        index = action_index(plan)
        self.assertEqual(index[("K27/ax1", KIND_CALIBRATION)].speed_limit, None)
        hot = index[("K41/ax2", KIND_AXLE_SPEED_LIMIT)]
        self.assertEqual(hot.speed_limit, 60)
        stop = index[("K58/ax3", KIND_INSPECTION_STOP)]
        self.assertIsNone(stop.speed_limit)
        self.assertEqual(len(plan.actions), 3)
        # The scheme fixes rule version and evidence digest.
        self.assertEqual(plan.rule_version, 1)
        self.assertTrue(plan.diagnosis_digest)
        self.assertEqual(plan.policy_version, "per-axle-v1")

    def test_supplement_phase_replaces_stop_with_calibration(self):
        rows = early_rows() + supplement_k58()
        plan = plan_per_axle_response(diagnose(rows), rule_version=2)
        self.assertEqual(plan.mode, "per-axle")
        self.assertEqual(plan.blind, ())
        index = action_index(plan)
        self.assertEqual(set(index), {
            ("K27/ax1", KIND_CALIBRATION),
            ("K41/ax2", KIND_AXLE_SPEED_LIMIT),
            ("K58/ax3", KIND_CALIBRATION),
        })
        self.assertEqual(index[("K41/ax2", KIND_AXLE_SPEED_LIMIT)].speed_limit, 60)
        self.assertNotIn(("K58/ax3", KIND_INSPECTION_STOP), index)

    def test_normal_target_receives_no_order_and_keeps_running(self):
        rows = [
            m("a1", "K27/ax1", "primary", "70"), m("a2", "K27/ax1", "primary", "70.5"),
            m("a3", "K27/ax1", "retest", "69.5"), m("a4", "K27/ax1", "retest", "70"),
            m("b1", "K41/ax2", "primary", "71"), m("b2", "K41/ax2", "primary", "71.5"),
            m("b3", "K41/ax2", "retest", "70.5"), m("b4", "K41/ax2", "retest", "71"),
            m("c1", "K58/ax3", "primary", "72"), m("c2", "K58/ax3", "primary", "72"),
            m("c3", "K58/ax3", "retest", "72"), m("c4", "K58/ax3", "retest", "72"),
        ]
        plan = plan_per_axle_response(diagnose(rows), rule_version=1)
        self.assertEqual(plan.actions, ())
        self.assertTrue(plan.active)
        self.assertEqual(plan.mode, "per-axle")

    def test_unstable_retest_also_gets_inspection_stop(self):
        rows = early_rows()
        # Replace K58 primary-only expectation with an unstable retest pair.
        rows += [
            m("k58r1", "K58/ax3", "retest", "80"),
            m("k58r2", "K58/ax3", "retest", "83"),  # span 3 > max_spread 1
        ]
        report = diagnose(rows)
        self.assertEqual(report.diagnoses["K58/ax3"].state, "unstable-retest")
        plan = plan_per_axle_response(report, rule_version=1)
        kinds = {a.target: a.kind for a in plan.actions}
        self.assertEqual(kinds["K58/ax3"], KIND_INSPECTION_STOP)
        self.assertIn("K58/ax3", plan.blind)

    def test_zero_span_pair_is_stable_and_decimal_exact(self):
        rows = [
            m("z1", "K27/ax1", "primary", "86.10"),
            m("z2", "K27/ax1", "primary", "86.10"),
            m("z3", "K27/ax1", "retest", "78.00"),
            m("z4", "K27/ax1", "retest", "78.00"),
        ]
        report = analyze_pairs(rows, AxleCatalog.from_mapping({"K27/ax1": 4}), POLICY)
        diagnosis = report.diagnoses["K27/ax1"]
        self.assertEqual(diagnosis.primary_span, Decimal("0.00"))
        self.assertEqual(diagnosis.retest_span, Decimal("0.00"))
        self.assertEqual(diagnosis.residual, Decimal("8.10"))
        self.assertEqual(diagnosis.state, "sensor-drift")
        # Decimal parsing preserves exact decimal semantics.
        self.assertEqual(parse_temperature("86.10"), Decimal("86.10"))
        self.assertEqual(parse_temperature("86.10") == parse_temperature("86.1"), True)

    def test_plan_digest_binds_diagnosis_and_strategy(self):
        blind = plan_per_axle_response(diagnose(early_rows()), 1)
        complete = plan_per_axle_response(diagnose(early_rows() + supplement_k58()), 1)
        self.assertNotEqual(blind.digest(), complete.digest())
        again = plan_per_axle_response(diagnose(early_rows()), 1)
        self.assertEqual(blind.digest(), again.digest())
        payload = blind.payload()
        self.assertEqual(payload["strategy"], STRATEGY_PER_AXLE)
        self.assertIn("strategy", blind.payload())


class TestSectionConservativeAlternativeRuleTable(unittest.TestCase):
    """The alternative strategy is implemented as a pure rule table; the
    delivery selects per-axle. These tests pin the mandated precedence: the
    80 km/h section order can never lift the K41/ax2 60 km/h axle order."""

    def test_complete_phase_section_plan_binds_80_and_60_precedence(self):
        plan = plan_section_conservative_response(
            diagnose(early_rows() + supplement_k58()), rule_version=1,
            section_id="Donghuan-line-7",
        )
        self.assertEqual(plan.strategy, STRATEGY_SECTION_CONSERVATIVE)
        self.assertEqual(plan.section_limit, 80)
        index = action_index(plan)
        section_targets = {
            a.target for a in plan.actions if a.kind == KIND_SECTION_SPEED_LIMIT
        }
        self.assertEqual(section_targets, set(CATALOG.targets))
        self.assertEqual(index[("K41/ax2", KIND_AXLE_SPEED_LIMIT)].speed_limit, 60)
        self.assertEqual(effective_speed_limits(plan), {
            "K27/ax1": 80,
            "K41/ax2": 60,  # strictest wins over the section 80
            "K58/ax3": 80,
        })
        self.assertEqual(index[("K27/ax1", KIND_CALIBRATION)].kind, KIND_CALIBRATION)
        self.assertEqual(index[("K58/ax3", KIND_CALIBRATION)].kind, KIND_CALIBRATION)

    def test_blind_phase_section_plan_adds_priority_retest(self):
        plan = plan_section_conservative_response(
            diagnose(early_rows()), rule_version=1, section_id="Sec-1",
        )
        self.assertEqual(plan.mode, "section-conservative-blind")
        index = action_index(plan)
        self.assertEqual(
            index[("K58/ax3", KIND_PRIORITY_RETEST)].kind, KIND_PRIORITY_RETEST
        )
        self.assertEqual(index[("K41/ax2", KIND_AXLE_SPEED_LIMIT)].speed_limit, 60)
        self.assertEqual(effective_speed_limits(plan)["K41/ax2"], 60)

    def test_section_plan_requires_section_id(self):
        with self.assertRaises(ValueError):
            plan_section_conservative_response(diagnose(early_rows()), 1, "  ")


if __name__ == "__main__":
    unittest.main()
