"""插单余时估计：按已等时长用条件生存概率估余时，九成把握赶上下个预约才接。"""
import math

from scipy.stats import norm


ACCEPT_THRESHOLD = 0.9


def components_from_diagnostics(diagnostics):
    return [
        {"mu": item["log_duration_mean"], "sigma": item["log_duration_scale"], "weight": item["weight"]}
        for item in diagnostics["components"]
    ]


def mixture_survival(log_seconds, components):
    return float(sum(
        item["weight"] * norm.sf((log_seconds - item["mu"]) / item["sigma"]) for item in components
    ))


def departure_probability(components, elapsed_seconds, horizon_seconds):
    """P(T <= elapsed + horizon | T >= elapsed)：已等 elapsed 的来宾在 horizon 内离台的概率。"""
    still_present = mixture_survival(math.log(elapsed_seconds), components)
    if still_present <= 1e-12:
        # 模型认为几乎不可能停留至今，余时按零处理。
        return 1.0
    remaining = mixture_survival(math.log(elapsed_seconds + horizon_seconds), components)
    return min(1.0, max(0.0, 1.0 - remaining / still_present))


def acceptance_basis(release_id, components, elapsed_seconds, horizon_seconds, probability, decided_from):
    return {
        "release_id": str(release_id),
        "decided_from": decided_from,
        "components": [
            {"log_duration_mean": item["mu"], "log_duration_scale": item["sigma"], "weight": item["weight"]}
            for item in components
        ],
        "elapsed_seconds": elapsed_seconds,
        "appointment_in_seconds": horizon_seconds,
        "accept_probability": probability,
        "threshold": ACCEPT_THRESHOLD,
    }
