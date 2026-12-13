"""Frozen-plan inputs, deterministic scoring, and content-free aggregates."""

import hashlib
import json
import math
import random
import re
from collections import Counter, defaultdict


CONTRACT = {
    "version": "checkpoint2-statistical-v2",
    "conditions": ["quiet/process-cold", "noise/process-cold", "quiet/warm", "noise/warm"],
    "trials_per_condition": 500, "unique_per_stratum": {"development": 2, "heldout": 6},
    "warm_group_max": 12, "warmups_per_group": 1, "seed": 371202,
    "percentiles": "nearest rank; noncompletions beyond finite latencies; report null rank if nonfinite",
    "latency": "worker final PCM validation through post-decode asset check",
    "counting": "all planned measured slots; pending slots absent from the outcomes ledger; warmups separate; strict on-time comparison",
    "wilson_confidence": 0.95, "bootstrap_resamples": 2000, "bootstrap_seed": 370202,
    "cluster": "clip bootstrap for process-cold; crossed clip and physical session bootstrap for warm; clip within corpus strata for WER",
    "progress": "frozen schedule; immutable attempted outcomes; resume only from a hash-verified cleanup boundary",
    "rollover": "reserve full 45s staging+decode plus existing cleanup reserve; new lease and warmup for pending warm slots",
    "cache": "fresh process only; filesystem cache not verified", "speech_max_seconds": 10, "clip_max_seconds": 12,
    "normalization": "Unicode casefold then ASCII [a-z0-9]+; no expansions",
    "heldout_wer": "first planned warm occurrence of each clip",
    "verdict": "95% of all trials strictly below 2.4s, nearest-rank P95 below 2.4s, heldout WER <= 8%",
    "classification": "pending slots or invalid evidence are inconclusive; on-time lower bound proves a pass; upper bound below 95% proves a miss",
}
LIMIT_NS = 2_400_000_000
P50_SOFT_NS = 900_000_000
UNKNOWN = {"ADMISSION_DENIED", "NOT_RUN", "CANCELLED", "TELEMETRY_UNAVAILABLE"}
ATTEMPT_STATUSES = UNKNOWN | {"OK", "LOAD_FAILED", "DECODE_FAILED", "TIMEOUT", "PRESSURE_REVOKED",
                              "ASSET_MISMATCH", "ALLOCATION_FAILED", "TRANSFER_FAILED"}


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def fingerprint(data):
    return hashlib.sha256(canonical(data)).hexdigest()


CONTRACT_SHA256 = fingerprint(CONTRACT)
FAST_TRACK_CONTRACT = {
    **{key: value for key, value in CONTRACT.items() if key != "unique_per_stratum"},
    "version": "checkpoint2-fast-track-v1",
    "trials_per_condition": 20,
    "recordings": {"development": 8, "heldout": 16},
    "development_import": {"count": 5, "source_contract": CONTRACT_SHA256},
    "corpus_plan": "fast-track-prompts-v1",
    "pilot": {"scope": "development-only", "cold_per_condition": 1, "warm_per_condition": 2,
              "warmups_per_warm_session": 1, "qualification": False},
    "interpretation": "preliminary target references; no production qualification",
}
PROFILES = {"full": CONTRACT, "fast-track": FAST_TRACK_CONTRACT}


def contract_digest(profile):
    return fingerprint(PROFILES[profile])


def require_contract(approved, profile="full"):
    if approved != contract_digest(profile):
        raise ValueError("the owner-approved statistics digest is required")


def normalize(text):
    return re.findall(r"[a-z0-9]+", text.casefold())


def word_errors(reference, hypothesis):
    ref, hyp = normalize(reference), normalize(hypothesis)
    if not ref:
        raise ValueError("reference has no scoreable words")
    previous = [(0, 0, index) for index in range(len(hyp) + 1)]
    for row, word in enumerate(ref, 1):
        current = [(0, row, 0)]
        for column, result in enumerate(hyp, 1):
            s, d, i = previous[column - 1]
            diagonal = (s + (word != result), d, i)
            s, d, i = previous[column]
            deletion = (s, d + 1, i)
            s, d, i = current[-1]
            insertion = (s, d, i + 1)
            current.append(min((diagonal, deletion, insertion), key=sum))
        previous = current
    return (*previous[-1], len(ref))


def percentile(values, q):
    return sorted(values)[math.ceil(len(values) * q) - 1] if values else None


def wilson(successes, total):
    if not total:
        return None
    z = 1.959963984540054
    rate = successes / total
    factor = 1 + z * z / total
    center = (rate + z * z / (2 * total)) / factor
    half = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total)) / factor
    return [max(0, center - half), min(1, center + half)]


def cluster_interval(strata, statistic, repeats=None, seed=None):
    if not strata or any(not clusters for clusters in strata):
        return None
    rng = random.Random(CONTRACT["bootstrap_seed"] if seed is None else seed)
    values = []
    for _ in range(CONTRACT["bootstrap_resamples"] if repeats is None else repeats):
        sampled = [item for clusters in strata for _ in clusters for item in rng.choice(clusters)]
        values.append(statistic(sampled))
    return [percentile(values, .025), percentile(values, .975)]


def timely_cluster(rows):
    clusters = defaultdict(list)
    for row in rows:
        clusters[row["clip_id"]].append(int(row["status"] == "OK" and row["elapsed_ns"] < LIMIT_NS))
    if not rows or not rows[0].get("condition", "").endswith("/warm"):
        return cluster_interval([list(clusters.values())], lambda x: sum(x) / len(x))
    if any(not row.get("session_id") for row in rows):
        return None
    sessions = sorted({row["session_id"] for row in rows})
    if len(clusters) < 2 or len(sessions) < 2:
        return None
    by_pair = defaultdict(lambda: [0, 0])
    for row in rows:
        pair = by_pair[row["clip_id"], row["session_id"]]
        pair[0] += int(row["status"] == "OK" and row["elapsed_ns"] < LIMIT_NS)
        pair[1] += 1
    rng = random.Random(CONTRACT["bootstrap_seed"])
    clips = sorted(clusters)
    values = []
    for _ in range(CONTRACT["bootstrap_resamples"]):
        clip_weights = Counter(rng.choices(clips, k=len(clips)))
        session_weights = Counter(rng.choices(sessions, k=len(sessions)))
        good = total = 0
        for (clip, session), (on_time, count) in by_pair.items():
            weight = clip_weights[clip] * session_weights[session]
            good += on_time * weight
            total += count * weight
        if total:
            values.append(good / total)
    return [percentile(values, .025), percentile(values, .975)] if len(values) == CONTRACT["bootstrap_resamples"] else None


def latency_summary(rows, planned, *, bootstrap=True):
    if (not 0 < planned or len(rows) > planned
            or any(row["status"] not in ATTEMPT_STATUSES for row in rows)):
        raise ValueError("invalid attempt population")
    rows = [row for row in rows if row["status"] != "NOT_RUN"]
    complete = [row["elapsed_ns"] for row in rows if row["status"] == "OK"]
    if any(type(n) is not int or n < 0 for n in complete):
        raise ValueError("invalid completed latency")
    on_time = sum(value < LIMIT_NS for value in complete)
    unknown = planned - len(rows) + sum(row["status"] in UNKNOWN for row in rows)
    required = (95 * planned + 99) // 100
    verdict = "INCONCLUSIVE"
    if len(rows) == planned:
        if on_time >= required:
            verdict = "TARGET_MET"
        elif on_time + unknown < required:
            verdict = "TARGET_NOT_MET"
    bounded = complete + [math.inf] * (planned - len(complete))
    ranks = {name: percentile(bounded, q) for name, q in (("p50", .5), ("p95", .95), ("p99", .99))}
    counts = Counter(row["status"] for row in rows)
    return {"verdict": verdict, "planned": planned, "recorded": len(rows), "on_time": on_time,
            "pending": planned - len(rows), "unresolved": unknown, "statuses": dict(sorted(counts.items())),
            "timely_wilson_95": wilson(on_time, planned),
            "wilson_note": "descriptive; attempts sharing conditions, clips or sessions may be correlated",
            "timely_cluster_95": timely_cluster(rows)
                if bootstrap and len(rows) == planned else None,
            "all_attempt_ns": {key: value if math.isfinite(value) else None for key, value in ranks.items()},
            "max_completed_ns": max(complete, default=None), "p50_soft_met": ranks["p50"] <= P50_SOFT_NS}


def accuracy_summary(scored, planned, *, bootstrap=True):
    if not 0 < planned or len(scored) > planned:
        raise ValueError("invalid accuracy population")
    counts = tuple(sum(row["errors"][index] for row in scored) for index in range(4))
    substitutions, deletions, insertions, reference_words = counts
    wer = sum(counts[:3]) / reference_words if reference_words else None
    verdict = "INCONCLUSIVE"
    if len(scored) == planned and reference_words:
        verdict = "TARGET_MET" if 100 * sum(counts[:3]) <= 8 * reference_words else "TARGET_NOT_MET"
    strata = defaultdict(lambda: defaultdict(list))
    for row in scored:
        strata[row["stratum"]][row["clip_id"]].append(row["errors"])
    return {"verdict": verdict, "scored": len(scored), "planned": planned, "wer": wer,
            "substitutions": substitutions, "deletions": deletions, "insertions": insertions,
            "reference_words": reference_words,
            "cluster_95": cluster_interval([list(group.values()) for group in strata.values()],
                lambda x: sum(sum(item[:3]) for item in x) / sum(item[3] for item in x))
                if bootstrap and len(scored) == planned else None}
