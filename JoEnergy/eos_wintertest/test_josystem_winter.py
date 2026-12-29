"""Reproducible EOS winter profile. All values are invented."""
import numpy as np
from akkudoktoreos.optimization.kernel import simulate
from akkudoktoreos.optimization.search import check_plan
from test_thermalsearch import band, small_house, solve_heat

def winter_run(blocked=None):
    hour = np.arange(96) / 4
    outdoor = np.interp(hour, [0, 7, 14, 23.75], [-5, -7, 1, -3])
    pv_wh = np.interp(hour, [0, 8, 12, 16, 23.75], [0, 0, 15, 0, 0])
    price = np.where((hour >= 17) & (hour < 21), 0.00042, 0.00022)
    problem, objective = small_house(
        96, outdoor, [band(20.0, 23.0)] * 96, price,
        temperature=[21.0, 21.0], pv=pv_wh, blocked=blocked,
    )
    plan = solve_heat(problem, objective)
    thermal = simulate(problem, plan.plan).thermal
    assert thermal is not None
    assert check_plan(problem, plan.plan) == []
    return thermal.temperature_c[0][:, 0], np.sum(thermal.electric_wh[0])

def test_regular_winter_day_reports_comfort():
    temp, energy = winter_run()
    assert len(temp) == 97
    assert np.isfinite(temp).all()
    assert energy > 0
    assert temp.min() >= 19.99  # numerical tolerance, not a real-world guarantee
    print(f"NOMINAL min_c={temp.min():.4f} max_c={temp.max():.4f} below_20_count={(temp[1:] < 19.99).sum()}")

def test_comfort_cannot_be_guaranteed_in_an_imposed_heat_block():
    # An artificial offline stress case, not a proposal to turn off a real heat pump.
    blocked = np.zeros(96, dtype=bool)
    blocked[0:32] = True
    temp, _ = winter_run(blocked=blocked)
    assert np.isfinite(temp).all()
    assert temp.min() < 19.99
    print(f"STRESS min_c={temp.min():.4f} below_20_count={(temp[1:] < 19.99).sum()}")
