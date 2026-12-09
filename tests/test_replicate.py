"""the real-emg meter reads the right 10 s, and a missing lead gives nan, not a crash."""

import mne
import numpy as np

from probe_eeg.replicate import emg_meter


def test_emg_meter_reads_each_pre_window():
    sf = 256
    t = np.arange(0, 120, 1 / sf)
    x = np.random.default_rng(0).normal(0, 1e-6, (2, len(t)))
    x[:, (t >= 50) & (t < 60)] += 20e-6 * np.sin(2 * np.pi * 80 * t[(t >= 50) & (t < 60)])
    raw = mne.io.RawArray(x, mne.create_info(["EMG1", "EMG2"], sf, "emg"))
    hot, calm = emg_meter(raw, np.array([60.05, 100.05]))  # pre windows 50-60 s and 90-100 s
    assert hot > calm + 1  # 10x the power, log10
    assert np.isnan(emg_meter(None, np.array([60.0]))).all()


def test_prompts_read_depth_per_prompt_and_drop_clicker_slips(tmp_path):
    import pandas as pd

    from probe_eeg.preprocess import UNKNOWN_QA_S
    from probe_eeg.replicate import prompts

    rows = [  # block, trial_type, onset, depth
        ("silent_probe", "prompt_window_begin", 100.0, None),
        ("silent_probe", "depth_rating", 103.0, 4),
        ("silent_probe", "confidence_rating", 105.5, None),
        ("silent_probe", "prompt_window_begin", 200.0, None),
        ("silent_probe", "depth_rating", 202.0, 8),  # a slip: not 1-5
        ("silent_probe", "prompt_window_begin", 300.0, None),  # never answered
        ("emerge", "prompt_window_begin", 400.0, None),  # self-timed block: not a prompt
        ("sapo_probe", "prompt_window_begin", 500.0, None),
        ("sapo_probe", "depth_rating", 501.0, 1),
        ("sapo_probe", "confidence_rating", 502.0, None),
    ]
    ev = pd.DataFrame(rows, columns=["block", "trial_type", "onset", "depth"])
    ev.to_csv(tmp_path / "events.tsv", sep="\t", index=False)
    p = prompts(tmp_path / "events.tsv")
    assert p.onset_s.tolist() == [100.0, 200.0, 300.0, 500.0]
    assert p.depth.tolist()[0] == 4 and p.depth.isna().tolist() == [False, True, True, False]
    assert p.qa_s.tolist() == [5.5, UNKNOWN_QA_S, UNKNOWN_QA_S, 2.0]
    assert p.probe.tolist() == [0, 1, 2, 0]
