"""Domain checks: censored mixture fit, remaining-time estimates, handoff plan."""
import pytest

from src.domain import algorithm, estimate, fixture, handoff
from src.domain.contract import Observation, Parameters


@pytest.fixture(scope="module")
def fitted():
    return algorithm.evaluate(fixture.sample_rows(), Parameters())


def test_fixture_fit_recovers_components(fitted):
    components = {item["label"]: item for item in fitted["diagnostics"]["components"]}
    assert components["quick"]["log_duration_mean"] == pytest.approx(3.20, abs=0.1)
    assert components["slow"]["log_duration_mean"] == pytest.approx(4.77, abs=0.1)
    assert fitted["diagnostics"]["converged"]
    assert fitted["diagnostics"]["censored_rows"] > 0


def test_holdout_gate_passes_for_fixture(fitted):
    assert fitted["metrics"]["holdout_mixture_log_gain"] >= 0.045
    assert fitted["metrics"]["long_duration_flags"] > 0


def test_fit_is_deterministic():
    first = algorithm.evaluate(fixture.sample_rows(), Parameters())
    second = algorithm.evaluate(fixture.sample_rows(), Parameters())
    assert first == second


def test_all_censored_rows_fail():
    rows = [{**row, "departed_seconds": None} for row in fixture.sample_rows()]
    with pytest.raises(ValueError, match="departed"):
        algorithm.evaluate(rows, Parameters())


def test_constant_durations_fail():
    rows = [dict(row, elapsed_seconds=10.0, departed_seconds=20.0) for row in fixture.sample_rows()]
    with pytest.raises(ValueError, match="wider spread"):
        algorithm.evaluate(rows, Parameters())


def test_records_carry_censoring_bounds(fitted):
    censored = [row for row in fitted["records"] if row["censored"]]
    assert censored, "fixture should produce censored sightings"
    for row in censored:
        assert row["departed_seconds"] is None
        assert row["elapsed_seconds"] >= 1
    exact = [row for row in fitted["records"] if not row["censored"]]
    assert all(row["departed_seconds"] >= row["elapsed_seconds"] for row in exact)


def test_departure_probability_behaviour(fitted):
    components = estimate.components_from_diagnostics(fitted["diagnostics"])
    short = estimate.departure_probability(components, 30, 5)
    long = estimate.departure_probability(components, 30, 1200)
    assert 0.0 <= short < long <= 1.0
    # 已等越久（进入慢成分尾部），短时内离台越没把握。
    assert estimate.departure_probability(components, 400, 30) < 0.9


def test_handoff_plan_capacity(fitted):
    records = fitted["records"]
    empty = handoff.plan(records, 0)
    assert empty["items"] == [] and empty["unassigned_desk_windows"] >= 0
    five = handoff.plan(records, 5)
    assert 0 < len(five["items"]) <= 5
    keys = {(item["desk"], item["return_wave"]) for item in five["items"]}
    assert len(keys) == len(five["items"]), "one sheet per desk wave"
    full = handoff.plan(records, 500)
    assert full["unassigned_desk_windows"] == 0
    for item in five["items"]:
        assert item["longest_reference_seconds"] >= 1


def test_observation_contract():
    with pytest.raises(Exception):
        Observation(id="a", desk="DQ-1", return_wave="w", items_returned=1,
                    elapsed_seconds=50, departed_seconds=40)
    row = Observation(id="a", desk="DQ-1", return_wave="w", items_returned=1, elapsed_seconds=50)
    assert row.departed_seconds is None
