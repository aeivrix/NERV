import numpy as np
import pandas as pd
import pytest
from sklearn.linear_model import LogisticRegression

from probe_eeg.tune_kaggle import feature_sets, gamma_features, summarize, tune


def test_features_ignore_labels_and_normalize_each_recording():
    rng = np.random.default_rng(42)
    meta = pd.DataFrame({"subject": ["a"] * 4 + ["b"] * 4, "session": ["s"] * 8, "y": [0, 1] * 4})
    eeg = rng.normal(size=(8, 3, 1280))
    ch = ["Fz", "C3", "O1"]
    features = feature_sets(meta, ch, eeg)
    flipped = feature_sets(meta.assign(y=1 - meta.y), ch, eeg)
    for key, x in features.items():
        np.testing.assert_array_equal(x, flipped[key])
        assert np.isfinite(x).all()
        np.testing.assert_allclose(x[:4].mean(axis=0), 0, atol=1e-10)
        np.testing.assert_allclose(x[4:].mean(axis=0), 0, atol=1e-10)


def test_outer_person_labels_cannot_affect_own_candidate_or_predictions():
    rng = np.random.default_rng(21)
    groups = np.repeat(np.arange(6), 8)
    y = np.tile([0, 1], 24)
    features = {
        "signal": y[:, None] + rng.normal(0, 0.3, (len(y), 1)),
        "noise": rng.normal(size=(len(y), 2)),
    }
    grid = [(key, key, LogisticRegression()) for key in features]
    scores, choices = tune(features, y, groups, grid)
    test = groups == 0
    changed_y = np.where(test, 1 - y, y)
    changed_scores, changed_choices = tune(features, changed_y, groups, grid)
    np.testing.assert_array_equal(scores[test], changed_scores[test])
    pd.testing.assert_series_equal(choices.iloc[0], changed_choices.iloc[0])
    result = summarize(y, groups, -scores, scores)
    assert result.loc[2, "model"] == "paired_delta"
    assert result.loc[2, "within_auc"] > 0


def test_nested_tuning_rejects_too_few_people():

    with pytest.raises(ValueError, match="at least four"):
        tune({}, np.array([0, 1, 0]), np.arange(3), [])


def test_gamma_reference_uses_aligned_256_hz_windows(tmp_path):
    meta = pd.DataFrame({"subject": ["a"] * 3, "session": ["s"] * 3})
    t = np.arange(2560) / 256
    gamma = np.array([1.0, 2.0, 4.0])[:, None, None] * np.sin(2 * np.pi * 80 * t)
    np.savez(tmp_path / "eegnet_pre.npz", pre_gamma=gamma)
    baseline = np.zeros((3, 3))
    values = gamma_features(tmp_path, meta, baseline)
    np.testing.assert_array_equal(values[:, :3], baseline)
    assert values.shape == (3, 5)
    assert np.all(np.diff(values[:, -1]) > 0)
