import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "research"))
spec = importlib.util.spec_from_file_location("medium_options", ROOT / "research/medium_options.py")
medium_options = importlib.util.module_from_spec(spec)
spec.loader.exec_module(medium_options)
counted_by = medium_options.counted_by


def test_a_medium_flag_lifted_by_the_classifier_is_dropped_by_the_no_lift_policies():
    out = counted_by("low", "medium", agrees=True)
    assert out == {
        "first_stage_now": True,
        "no_lift": False,
        "option_one": True,
        "option_one_no_lift": False,
    }


def test_a_medium_flag_from_rule_evidence_still_needs_the_second_stage_under_option_one():
    assert counted_by("medium", "medium", agrees=False) == {
        "first_stage_now": True,
        "no_lift": True,
        "option_one": False,
        "option_one_no_lift": False,
    }
    assert all(counted_by("medium", "medium", agrees=True).values())


def test_high_rule_evidence_counts_under_every_policy_and_watch_under_none():
    assert all(counted_by("high", "high", agrees=False).values())
    assert not any(counted_by("none", "watch", agrees=True).values())


def test_sample_b_is_never_read():
    assert "b" not in medium_options.DEVELOPMENT
