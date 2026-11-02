"""Run-level split assignment (UT-02, Step 5G)."""

import pytest

from traffic_data import pipeline

SPLIT = {"train_seeds": [42, 43, 44], "validation_seeds": [45], "test_seeds": [46]}


def manifests():
    return {f"{s}_seed{seed}": {"scenario_id": s, "seed": seed}
            for s in ("low", "medium", "high", "asymmetric") for seed in (42, 43, 44, 45, 46)}


def test_each_run_gets_exactly_one_split_and_scenarios_are_stratified():
    a = pipeline.assign_splits(manifests(), SPLIT)
    assert len(a) == 20 and set(a.values()) == {"train", "validation", "test"}
    for split, n in (("train", 3), ("validation", 1), ("test", 1)):
        for scen in ("low", "medium", "high", "asymmetric"):
            assert sum(1 for r, sp in a.items() if sp == split and r.startswith(scen + "_")) == n


def test_same_seed_lands_in_same_split_across_scenarios():
    # medium and asymmetric share departure times for equal seeds; they must not be split apart
    a = pipeline.assign_splits(manifests(), SPLIT)
    for seed in (42, 43, 44, 45, 46):
        assert len({a[f"{s}_seed{seed}"] for s in ("low", "medium", "high", "asymmetric")}) == 1


def test_seed_in_two_splits_is_rejected():
    with pytest.raises(ValueError):
        pipeline.assign_splits(manifests(), dict(SPLIT, test_seeds=[45]))


def test_unlisted_seed_is_unassigned_not_silently_added():
    m = manifests()
    m["low_seed99"] = {"scenario_id": "low", "seed": 99}
    assert pipeline.assign_splits(m, SPLIT)["low_seed99"] == "unassigned"
