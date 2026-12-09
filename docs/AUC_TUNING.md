# Exploratory AUC tuning on the Kaggle export

This experiment does not replace any frozen NERV result. It uses the public
[NERV: Mind before the bell](https://www.kaggle.com/datasets/algorithmicbit/nerv-mind-before-the-bell)
export of 485 pre-probe EEG windows from 22 ds001787 participants.

Archive SHA-256 used here: `53576dcc73672a5b64dff947419d4e4d34b157cf65896aa232c8532304ac84b3`.

## Results

| Method | Pair-weighted within-person ROC AUC | Interpretation |
|---|---:|---|
| Kaggle baseline: theta + alpha + beta shrinkage LDA | 0.561 | Same-export baseline, held out by person |
| Kaggle A+G analogue | 0.579 | Same export and splits, including gamma and high gamma |
| Nested feature and model selection | 0.584 | Fair comparison to the same-export baseline |
| Fixed theta-only shrinkage LDA | 0.645 | Best observed fixed candidate; needs independent confirmation |
| Original A + gamma (stage 9) | 0.599 | Published reference, different preprocessing, not a paired comparison |

The nested procedure gained **0.023 AUC** relative to the Kaggle baseline
(paired participant-bootstrap 95% interval **−0.039 to +0.097**). It did not
beat the original 0.599. The fixed theta-only candidate gained 0.084 over the
Kaggle baseline, but it was the winner of an exploratory comparison on these
participants. It is not an unbiased estimate for a newly selected model. The
[existing audit](AUDIT.md) also found theta-only much weaker in the second
lab. Confirm it on independent data before replacing the baseline.

The 0.599 reference comes from [stage 9](GAMMA_RESULTS.md). The paired comparison
here uses EEG waveforms in the Kaggle export, not the original stage 9 feature
table. As an extra same-export comparator, the run reconstructs an A+G analogue
by adding 30–45 Hz and 65–95 Hz band powers from the aligned 256 Hz
gamma-kept waveform. Unlike the published stage 9 pipeline, the analogue uses
the 128 Hz base waveforms and computes session scaling on the exported probes.

## Evaluation

- Inputs are EEG only: 10-second pre-probe Welch log band powers, low-frequency
  subsets, spatial averages and a four-second contrast. Participant and session
  identifiers define preprocessing and splits; they are not predictor columns.
- The outer split leaves a whole participant out. Five grouped inner folds
  compare 22 feature/model combinations using pair-weighted within-person AUC.
  The best inner candidate is refitted on the outer training participants and
  scored on the untouched participant. Fold-level choices are saved.
- Like the Kaggle baseline, normalization uses all probes in each recording
  without labels. That makes this an offline evaluation, not a live forecast.
- AUC compares mind-wandering and meditation probes within each participant,
  weighted by the number of positive-negative pairs. Intervals resample
  participants with their existing out-of-fold scores; they do not account for
  reselecting the best fixed candidate or for generalization to another lab.

## Reproduce

Download and extract the Kaggle dataset, then run from the repository root:

```sh
uv run python -m probe_eeg.tune_kaggle /path/to/extracted/export
```

The command writes [metrics.csv](../results/auc_tuning/metrics.csv),
[fixed_candidates.csv](../results/auc_tuning/fixed_candidates.csv), and
[outer_choices.csv](../results/auc_tuning/outer_choices.csv).
