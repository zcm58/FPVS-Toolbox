import pandas as pd

from Tools.Stats.analysis import stats_analysis


def test_aggregate_bca_sum_four_decimals(tmp_path):
    # Create dataframe with 4-decimal freq columns
    cols = ['6.0000_Hz', '7.2000_Hz', '12.0000_Hz']
    idx = ['F3', 'F4', 'Fz']
    data = [[1, 2, 3], [4, 5, 6], [7, 8, 9]]
    df = pd.DataFrame(data, index=idx, columns=cols)
    df.insert(0, 'Electrode', df.index)
    file_path = tmp_path / 'data.xlsx'
    df_z = pd.DataFrame(
        [[0.0, 2.0, 0.0], [0.0, 2.0, 0.0], [0.0, 2.0, 0.0]],
        index=idx,
        columns=cols,
    )
    df_z.insert(0, 'Electrode', df_z.index)
    with pd.ExcelWriter(file_path) as writer:
        df.to_excel(writer, sheet_name='BCA (uV)', index=False)
        df_z.to_excel(writer, sheet_name=stats_analysis.SUMMED_BCA_Z_SHEET_NAME, index=False)
    stats_analysis.set_rois({'TestROI': idx})
    logs = []
    result = stats_analysis.aggregate_bca_sum(str(file_path), 'TestROI', base_freq='6.0', log_func=logs.append)
    assert not any('No matching BCA freq columns' in m for m in logs)
    # Only 7.2 Hz should be included (not multiple of base freq)
    assert result == df['7.2000_Hz'].mean()


def test_summed_bca_uses_all_unrounded_terms(tmp_path):
    from Tools.Stats.analysis.dv_policy_fixed_predefined import _aggregate_bca_sum_harmonics_for_all_rois
    from Tools.Stats.analysis.dv_policy_group_significant import _aggregate_bca_for_all_rois

    columns = ["1.2000_Hz", "2.4000_Hz", "3.6000_Hz"]
    members = ["O1", "O2", "OZ"]
    path = tmp_path / "cancellation.xlsx"
    raw = pd.DataFrame([[0.1, 1e-20, 0], [-0.1, 0, 0], [0, 0, 0]], columns=columns)
    scores = pd.DataFrame(3., index=raw.index, columns=columns)
    with pd.ExcelWriter(path) as writer:
        for frame, sheet in ((raw, "BCA (uV)"), (scores, stats_analysis.SUMMED_BCA_Z_SHEET_NAME)):
            frame.insert(0, "Electrode", members)
            frame.to_excel(writer, sheet_name=sheet, index=False)
    actual = []
    for aggregate in (_aggregate_bca_for_all_rois, _aggregate_bca_sum_harmonics_for_all_rois):
        values, provenance = aggregate(
            file_path=str(path), rois={"All": members}, log_func=lambda *_: None,
            harmonic_freqs=[1.2, 2.4, 3.6], strict_source=True, provenance_enabled=True,
        )
        assert provenance["All"]["used_electrodes"] == members
        actual.append(values["All"])
    actual.append(stats_analysis.aggregate_bca_sum(
        str(path), "All", base_freq=6.0, log_func=lambda *_: None, rois={"All": members},
    ))
    assert actual == [1e-20 / 3] * 3
