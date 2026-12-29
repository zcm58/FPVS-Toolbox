import pandas as pd
import pytest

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


@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("invalid_sheet", ["BCA (uV)", "Z Score"])
@pytest.mark.parametrize("flag", [False, True])
def test_harmonic_policies_reject_boolean_measurements(tmp_path, compact, invalid_sheet, flag):
    from Main_App.io import (
        CONDITION_MANIFEST_SHEET, condition_manifest_frame, write_condition_companion,
    )
    from Tools.Stats.analysis.dv_policy_fixed_predefined import _aggregate_bca_sum_harmonics_for_all_rois
    from Tools.Stats.analysis.dv_policy_group_significant import _aggregate_bca_for_all_rois

    frames = {
        name: pd.DataFrame({"Electrode": ["O1", "O2"], "1.2000_Hz": [3.0, 4.0]})
        for name in ("BCA (uV)", "Z Score")
    }
    frames[invalid_sheet]["1.2000_Hz"] = [flag, 4.0]
    path = tmp_path / "values.xlsx"
    with pd.ExcelWriter(path) as writer:
        if compact:
            descriptor = write_condition_companion(path, frames)
            condition_manifest_frame(descriptor).to_excel(
                writer, sheet_name=CONDITION_MANIFEST_SHEET, index=False,
            )
        else:
            for name, frame in frames.items():
                frame.to_excel(writer, sheet_name=name, index=False)
    rois = {"Occipital": ["O1", "O2"]}
    with pytest.raises(RuntimeError, match="nonfinite"):
        stats_analysis.aggregate_bca_sum(
            str(path), "Occipital", base_freq="6.0", rois=rois, log_func=lambda *_: None,
        )
    if invalid_sheet == "BCA (uV)":
        for aggregate in (_aggregate_bca_for_all_rois, _aggregate_bca_sum_harmonics_for_all_rois):
            with pytest.raises(RuntimeError, match="nonfinite"):
                aggregate(
                    file_path=str(path), rois=rois, log_func=lambda *_: None,
                    harmonic_freqs=[1.2], provenance_enabled=False, strict_source=True,
                )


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
