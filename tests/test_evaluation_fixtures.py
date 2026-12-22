"""Keep the M0 synthetic evidence checks in the regular unit suite."""

import json
from pathlib import Path
from runpy import run_path


def test_synthetic_evidence_report(project_root: Path) -> None:
    fixtures = project_root / "evaluation/fixtures"
    check = run_path(str(fixtures / "check_fr07_synthetic.py"))["run_all_checks"]
    report = check(fixtures / "synthetic_annotations.json", fixtures / "synthetic_fr07_runs.json")
    assert report == json.loads((fixtures / "fr07_synthetic_check_report.json").read_bytes())
