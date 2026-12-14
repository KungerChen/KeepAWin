import json

import pytest

from checks.long_archive import trial


def test_archive_catchup_reopen_and_restore():
    # A smaller continuous run of the same SQLCipher path as the ten-year trial.
    result = trial(years=1, entries=500)
    assert result["weekly_complete"]
    assert result["weekly_due"] == result["weekly_generated"] == 52
    assert result["period_reports"] == {"month": 12, "quarter": 4, "half": 2, "year": 1}
    assert result["review_queue"]["states"] == {"queued": 500}
    assert result["review_queue"]["max_days"] == 7
    assert result["reopens"] == 2 and result["weekly_pending"] == 0
    assert result["restored_reports"] == 71
    assert result["verified_weekly_references"] > 500
    assert result["verified_period_references"] > 500
    assert "sample " not in json.dumps(result)


def test_trial_requires_dense_fixture():
    with pytest.raises(ValueError, match="one_row_per_day_required"):
        trial(years=1, entries=364)
