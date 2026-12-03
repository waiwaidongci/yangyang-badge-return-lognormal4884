"""Model patrol sightings and distinguish the latent slower component.

巡场只遇见尚未办完的来宾，观测按已等时长修正：
- 已离台（departed_seconds 已知）：贡献密度 f(t)。
- 未离台（只看到已等 e）：总时长记为下限，贡献生存概率 S(e)。
E 步的责任度同样按此修正；M 步对未离台者用截尾正态的条件矩填补，
构成标准的删失混合 EM。留出集用同一删失似然比较两成分与单成分，
整场过原门槛才排复看。
"""
import numpy as np
from scipy.special import logsumexp, ndtr
from scipy.stats import norm

from src.domain.numeric import number


SEED = 92623
MIN_COMPONENT_SHARE = 0.06
MIN_SPREAD_IN_LOG_SECONDS = 0.08
MIN_EXACT_ROWS = 8
MAX_EM_ITERATIONS = 500
EM_TOLERANCE = 1e-7
RESTARTS = 6


def _sightings(rows):
    elapsed = np.array([row["elapsed_seconds"] for row in rows], dtype=float)
    departed = np.array(
        [row["departed_seconds"] if row["departed_seconds"] is not None else 1.0 for row in rows],
        dtype=float,
    )
    exact = np.array([row["departed_seconds"] is not None for row in rows], dtype=bool)
    return np.log(elapsed), np.log(departed), exact


def _component_terms(means, scales, log_elapsed, log_departed, exact):
    """Log of each component's contribution: f(t) if exact else S(e)."""
    terms = np.full((len(log_elapsed), len(means)), -np.inf)
    for k in range(len(means)):
        terms[~exact, k] = norm.logsf(log_elapsed[~exact], loc=means[k], scale=scales[k])
        terms[exact, k] = norm.logpdf(log_departed[exact], loc=means[k], scale=scales[k])
    return terms


def _safe_softmax(log_values):
    peak = np.max(log_values, axis=1, keepdims=True)
    peak = np.where(np.isfinite(peak), peak, 0.0)
    weights = np.exp(log_values - peak)
    total = weights.sum(axis=1, keepdims=True)
    total = np.where(total > 0, total, 1.0)
    return weights / total


def _e_step(weights, means, scales, log_elapsed, log_departed, exact):
    terms = _component_terms(means, scales, log_elapsed, log_departed, exact)
    weighted = terms + np.log(np.clip(weights, 1e-300, None))
    likelihood = float(np.sum(logsumexp(weighted, axis=1)))
    return _safe_softmax(weighted), likelihood


def _mills(alpha):
    """Inverse Mills ratio lambda(alpha) = phi(alpha) / sf(alpha), tail-safe."""
    alpha = np.asarray(alpha, dtype=float)
    survival = norm.sf(alpha)
    ratio = np.empty_like(alpha)
    safe = survival > 1e-290
    ratio[safe] = norm.pdf(alpha[safe]) / survival[safe]
    tail = np.maximum(alpha[~safe], 1e-6)
    ratio[~safe] = tail + 1.0 / tail
    return ratio


def _m_step(gamma, means, scales, log_elapsed, log_departed, exact):
    share = gamma.sum(axis=0)
    share = np.maximum(share, 1e-12)
    first = np.where(exact, log_departed, 0.0)
    second = np.where(exact, log_departed**2, 0.0)
    new_means = np.empty_like(means)
    new_scales = np.empty_like(scales)
    for k in range(len(means)):
        if np.any(~exact):
            alpha = (log_elapsed[~exact] - means[k]) / scales[k]
            lam = _mills(alpha)
            fill = means[k] + scales[k] * lam
            variance = np.maximum(scales[k] ** 2 * (1.0 + alpha * lam - lam**2), 0.0)
            first = first.copy()
            second = second.copy()
            first[~exact] = fill
            second[~exact] = variance + fill**2
        mu = float(gamma[:, k] @ first / share[k])
        var = float(gamma[:, k] @ (second - 2.0 * mu * first + mu**2) / share[k])
        new_means[k] = mu
        new_scales[k] = np.sqrt(max(var, 1e-10))
    return share / share.sum(), new_means, new_scales


def _initial(log_elapsed, log_departed, exact, n_components, rng, restart):
    observed = np.where(exact, log_departed, log_elapsed)
    if n_components == 1:
        return (np.array([1.0]), np.array([observed.mean()]),
                np.array([max(observed.std(), 0.15)]))
    cut = np.quantile(observed, 0.35 + 0.06 * restart)
    low, high = observed[observed <= cut], observed[observed > cut]
    if len(low) < 2 or len(high) < 2:
        low, high = observed[observed <= np.median(observed)], observed[observed > np.median(observed)]
    jitter = rng.normal(0.0, 0.02, size=2)
    means = np.array([low.mean(), high.mean()]) + jitter
    scales = np.array([max(low.std(), 0.15), max(high.std(), 0.15)])
    portion = np.clip(len(low) / len(observed), 0.2, 0.8)
    return np.array([portion, 1.0 - portion]), means, scales


def _fit(log_elapsed, log_departed, exact, n_components, rng):
    best = None
    starts = RESTARTS if n_components > 1 else 1
    for restart in range(starts):
        weights, means, scales = _initial(log_elapsed, log_departed, exact, n_components, rng, restart)
        likelihood, converged, iterations = -np.inf, False, 0
        for iterations in range(1, MAX_EM_ITERATIONS + 1):
            gamma, current = _e_step(weights, means, scales, log_elapsed, log_departed, exact)
            weights, means, scales = _m_step(gamma, means, scales, log_elapsed, log_departed, exact)
            if abs(current - likelihood) <= EM_TOLERANCE * (1.0 + abs(current)):
                converged = True
                break
            likelihood = current
        gamma, final = _e_step(weights, means, scales, log_elapsed, log_departed, exact)
        if best is None or final > best["log_likelihood"]:
            best = {"weights": weights, "means": means, "scales": scales,
                    "converged": converged, "iterations": iterations, "log_likelihood": final}
    return best


def evaluate(rows, params):
    log_elapsed, log_departed, exact = _sightings(rows)
    ordered = np.array(sorted(range(len(rows)), key=lambda i: rows[i]["id"]))
    shuffled = np.random.default_rng(SEED).permutation(ordered)
    holdout = shuffled[::5]
    reference = np.delete(shuffled, np.s_[::5])
    observed = np.where(exact, log_departed, log_elapsed)
    if np.std(observed[reference]) < 0.12 or len(np.unique(observed[reference])) < 8:
        raise ValueError("Collect a wider spread of anonymous desk durations before fitting a mixture.")
    if int(exact[reference].sum()) < MIN_EXACT_ROWS:
        raise ValueError("Too few departed sessions. Keep following patrol sightings until more guests leave.")
    rng = np.random.default_rng(SEED)
    model = _fit(log_elapsed[reference], log_departed[reference], exact[reference], 2, rng)
    baseline = _fit(log_elapsed[reference], log_departed[reference], exact[reference], 1, rng)
    if not model["converged"] or not baseline["converged"]:
        raise ValueError("The duration mixture fit did not converge. Collect further sightings.")
    weights, means, scales = model["weights"], model["means"], model["scales"]
    if (float(np.min(weights)) < MIN_COMPONENT_SHARE or float(np.min(scales)) < MIN_SPREAD_IN_LOG_SECONDS
            or np.ptp(means) < 0.25):
        raise ValueError("The fitted fast and slow duration components are not sufficiently supported.")
    mixture_terms = _component_terms(means, scales, log_elapsed[holdout], log_departed[holdout], exact[holdout])
    mixture_logs = logsumexp(mixture_terms + np.log(np.clip(weights, 1e-300, None)), axis=1)
    base_terms = _component_terms(baseline["means"], baseline["scales"],
                                  log_elapsed[holdout], log_departed[holdout], exact[holdout])
    baseline_logs = base_terms[:, 0] + np.log(baseline["weights"][0])
    # Both censored log likelihoods use the same elapsed-time adjustment.
    gain = float(np.mean(mixture_logs - baseline_logs))
    gamma, _ = _e_step(weights, means, scales, log_elapsed, log_departed, exact)
    slow = int(means.argmax())
    horizon = np.where(exact, log_departed, log_elapsed)
    slower_than = ndtr(-(horizon[:, None] - means) / scales) @ weights
    records = []
    for i, row in enumerate(rows):
        records.append({
            "id": row["id"], "desk": row["desk"], "return_wave": row["return_wave"],
            "items_returned": row["items_returned"],
            "elapsed_seconds": row["elapsed_seconds"], "departed_seconds": row["departed_seconds"],
            "censored": bool(not exact[i]),
            "slow_component_share": number(gamma[i, slow]), "survival_probability": number(slower_than[i]),
            "review": bool(gamma[i, slow] >= 0.65 and slower_than[i] <= params.review_tail),
        })
    return {
        "metrics": {
            "holdout_mixture_log_gain": number(gain),
            "holdout_mean_dwell_seconds": number(np.mean(np.exp(horizon[holdout]))),
            "long_duration_flags": sum(record["review"] for record in records),
        },
        "diagnostics": {
            "fit_rows": len(reference), "holdout_rows": len(holdout),
            "exact_rows": int(exact[reference].sum()), "censored_rows": int((~exact[reference]).sum()),
            "seed": SEED, "review_tail": params.review_tail,
            "iterations": model["iterations"], "converged": bool(model["converged"]),
            "components": [{
                "label": "slow" if i == slow else "quick",
                "median_seconds": number(np.exp(means[i])),
                "log_duration_mean": number(means[i]),
                "log_duration_scale": number(scales[i]),
                "weight": number(weights[i]),
            } for i in np.argsort(means)],
        },
        "records": records,
    }
