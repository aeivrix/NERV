"""Exploratory nested participant-held-out tuning on the ds001787 Kaggle EEG export."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.signal import welch
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupKFold, LeaveOneGroupOut, cross_val_predict
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from probe_eeg.models import bootstrap_ci, lda, loso, within_auc

BANDS = {"delta": (1, 4), "theta": (4, 8), "alpha": (8, 13), "beta": (13, 30)}
BASELINE = ("theta", "alpha", "beta")
REGIONS = {
    "frontal": ("AF", "Fp", "F"),
    "central": ("FC", "C", "CP"),
    "posterior": ("P", "PO", "O", "Iz"),
    "temporal": ("FT", "T", "TP"),
}


def load_inputs(folder):
    labels = pd.read_csv(folder / "labels.csv")
    channels = pd.read_csv(folder / "channels.csv").sort_values("index")
    with np.load(folder / "eegnet_pre.npz", allow_pickle=False) as data:
        x = data["pre"].astype(np.float32)
        np.testing.assert_array_equal(labels.subject, data["groups"])
        np.testing.assert_array_equal(labels.label, data["y"])
    np.testing.assert_array_equal(labels.row, np.arange(len(x)))
    np.testing.assert_array_equal(channels["index"], np.arange(x.shape[1]))
    if x.shape[-1] != 1280 or not np.isfinite(x).all():
        raise ValueError("Expected finite 10-second EEG windows sampled at 128 Hz")
    meta = labels[["subject", "session", "probe"]].assign(y=labels.label)
    if meta.duplicated(["subject", "session", "probe"]).any():
        raise ValueError("Duplicate probes in Kaggle export")
    return meta, channels.channel.tolist(), x


def session_z(x, meta):
    """Match the offline baseline's label-free normalization per recording."""
    values = pd.DataFrame(x)
    group = values.groupby([meta.subject, meta.session])
    scale = group.transform("std").replace(0, np.nan)
    return ((values - group.transform("mean")) / scale).fillna(0).to_numpy()


def log_power(x, bands=BANDS, *, sample_rate=128):
    freq, power = welch(x, fs=sample_rate, nperseg=2 * sample_rate, axis=-1)
    return {
        band: np.log10(np.maximum(power[..., (freq >= lo) & (freq < hi)].mean(-1), 1e-30))
        for band, (lo, hi) in bands.items()
    }


def feature_sets(meta, channels, x):
    full = log_power(x)
    short = log_power(x[..., -512:])
    region_idx = [
        [i for i, name in enumerate(channels) if name.rstrip("0123456789z") in prefixes]
        for prefixes in REGIONS.values()
    ]
    region_idx = [idx for idx in region_idx if idx]
    midline = [i for i, name in enumerate(channels) if name in {"AFz", "Fz", "FCz", "Cz"}]

    def pool(power, bands):
        return [
            power[b][:, idx].mean(axis=1, keepdims=True)
            for b in bands
            for idx in [[*range(len(channels))], *region_idx, *([midline] if midline else [])]
        ]

    def z(parts):
        return session_z(np.concatenate(parts, axis=1), meta)

    return {
        "baseline": z([full[b] for b in BASELINE]),
        "delta_plus_all": z([full[b] for b in BANDS]),
        "theta_channels": z([full["theta"]]),
        "low_channels": z([full["delta"], full["theta"]]),
        "low_regions": z(pool(full, ("delta", "theta"))),
        "all_regions": z(
            pool(full, BANDS) + pool({"ratio": full["beta"] - full["theta"]}, ["ratio"])
        ),
        "multiscale_regions": z(
            pool(full, BANDS) + pool({b: short[b] - full[b] for b in BANDS}, BANDS)
        ),
    }


def model_grid():
    """Small fixed search space; no feature decisions made on outer-fold labels."""
    grid = [("baseline", "baseline", lda())]
    for name in (
        "delta_plus_all",
        "theta_channels",
        "low_channels",
        "low_regions",
        "all_regions",
        "multiscale_regions",
    ):
        grid.append((name + "/lda", name, lda()))
        for c in (0.01, 0.1):
            grid.append(
                (
                    f"{name}/ridge-{c}",
                    name,
                    make_pipeline(StandardScaler(), LogisticRegression(C=c)),
                )
            )
    for name in ("low_regions", "all_regions", "multiscale_regions"):
        grid.append(
            (
                name + "/boost",
                name,
                HistGradientBoostingClassifier(
                    max_iter=75,
                    learning_rate=0.05,
                    max_leaf_nodes=5,
                    min_samples_leaf=25,
                    l2_regularization=2.0,
                    early_stopping=False,
                    random_state=42,
                ),
            )
        )
    return grid


def tune(features, y, groups, grid=None):
    """Choose separately in each outer fold by inner out-of-person predictions."""
    grid = model_grid() if grid is None else grid
    if np.unique(groups).size < 4:
        raise ValueError("Nested evaluation needs at least four participants")
    scores = np.full(len(y), np.nan)
    choices = []
    for train, test in LeaveOneGroupOut().split(y, y, groups):
        inner_groups, inner_y = groups[train], y[train]
        inner = list(
            GroupKFold(n_splits=min(5, len(np.unique(inner_groups)))).split(
                inner_y, inner_y, inner_groups
            )
        )
        candidates = []
        for name, feature, model in grid:
            x = features[feature][train]
            pred = np.empty(len(train))
            for fit, validate in inner:
                model.fit(x[fit], inner_y[fit])
                pred[validate] = model.decision_function(x[validate])
            auc, _ = within_auc(inner_y, pred, inner_groups)
            candidates.append((auc, name, feature, model))
        auc, name, feature, model = max(candidates, key=lambda row: row[0])
        model.fit(features[feature][train], y[train])
        scores[test] = model.decision_function(features[feature][test])
        choices.append({"subject": groups[test[0]], "candidate": name, "inner_auc": auc})
    return scores, pd.DataFrame(choices)


def summarize(y, groups, baseline, tuned):
    a, per_a = within_auc(y, baseline, groups)
    b, per_b = within_auc(y, tuned, groups)
    counts = pd.DataFrame({"subject": groups, "y": y}).groupby("subject").y.agg(["sum", "size"])
    weights = counts["sum"] * (counts["size"] - counts["sum"])
    rows = []
    for model, score, per in (
        ("kaggle_lda", a, per_a),
        ("nested_tuned", b, per_b),
        ("paired_delta", b - a, per_b - per_a),
    ):
        lo, hi = bootstrap_ci(per, weights.loc[per.index])
        rows.append(
            {
                "model": model,
                "within_auc": score,
                "ci_lo": lo,
                "ci_hi": hi,
                "n_probes": len(y),
                "n_subjects": len(counts),
            }
        )
    return pd.DataFrame(rows)


def gamma_features(folder, meta, baseline):
    """Approximate stage 9 A+G with both aligned waveform arrays in the export."""
    with np.load(folder / "eegnet_pre.npz", allow_pickle=False) as data:
        gamma = data["pre_gamma"].astype(np.float32)
    n_channels = baseline.shape[1] // len(BASELINE)
    if gamma.shape != (len(meta), n_channels, 2560) or not np.isfinite(gamma).all():
        raise ValueError("Expected aligned 10-second gamma-kept EEG windows at 256 Hz")
    power = log_power(gamma, {"gamma": (30, 45), "high": (65, 95)}, sample_rate=256)
    return np.column_stack([baseline, session_z(np.column_stack(list(power.values())), meta)])


def fixed_candidate_scores(features, y, groups, baseline, gamma):
    """Show all candidates, not just the best observed on these participants."""
    rows = []
    comparators = [*model_grid(), ("kaggle_gamma_lda", "gamma_reference", lda())]
    features = features | {"gamma_reference": gamma}
    for name, key, model in comparators:
        scores = cross_val_predict(
            model,
            features[key],
            y,
            groups=groups,
            cv=LeaveOneGroupOut(),
            method="decision_function",
        )
        result = summarize(y, groups, baseline, scores)
        rows.append(
            result.iloc[1].to_dict()
            | {"model": name, "delta_vs_baseline": result.iloc[2].within_auc}
        )
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--out", type=Path, default=Path("results/auc_tuning"))
    args = parser.parse_args()
    meta, channels, x = load_inputs(args.folder)
    features = feature_sets(meta, channels, x)
    gamma = gamma_features(args.folder, meta, features["baseline"])
    y, groups = meta.y.to_numpy(), meta.subject.to_numpy()
    with threadpool_limits(limits=1):
        baseline = loso(features["baseline"], y, groups)
        scores, choices = tune(features, y, groups)
        fixed = fixed_candidate_scores(features, y, groups, baseline, gamma)
    summary = summarize(y, groups, baseline, scores)
    args.out.mkdir(parents=True, exist_ok=True)
    summary.to_csv(args.out / "metrics.csv", index=False)
    choices.to_csv(args.out / "outer_choices.csv", index=False)
    fixed.to_csv(args.out / "fixed_candidates.csv", index=False)
    print(summary.to_string(index=False))


if __name__ == "__main__":
    main()
