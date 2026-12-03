"""Generate anonymous patrol sightings of meeting supply returns from two duration regimes."""
import numpy as np


WAVES = ("session-close", "midday-break", "wrap-up")


def sample_rows():
    rng = np.random.default_rng(13997)
    rows = []
    for i in range(180):
        slow = rng.random() < 0.33
        total = float(rng.lognormal(4.77 if slow else 3.20, 0.30 if slow else 0.18))
        elapsed = total * float(rng.uniform(0.15, 0.9))
        seen_leave = rng.random() < 0.6
        items = int(rng.integers(2, 8) if slow else rng.integers(1, 4))
        rows.append({
            "id": f"dq-return-{i + 1:03d}", "desk": f"DQ-{i % 6 + 1}",
            "return_wave": WAVES[(i // 6) % len(WAVES)],
            "items_returned": items,
            "elapsed_seconds": round(elapsed, 3),
            "departed_seconds": round(total, 3) if seen_leave else None,
        })
    return rows
