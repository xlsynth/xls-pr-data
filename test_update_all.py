# SPDX-License-Identifier: Apache-2.0

from unittest import mock

import pytest

import accumulate_piper_commits as piper
import update_all


@pytest.fixture
def reports(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    steps = mock.Mock()
    monkeypatch.setattr(update_all.accumulate_pr_data, "main", steps.collect)
    monkeypatch.setattr(update_all.plot_pr_delays, "main", steps.delays)
    monkeypatch.setattr(update_all.plot_pr_counts, "main", steps.counts)
    monkeypatch.setattr(update_all.generate_pr_links_table, "main", steps.links)
    return steps


def test_default_update_only_refreshes_pr_reports(reports, monkeypatch):
    monkeypatch.setattr(piper, "export_commits", reports.piper)
    update_all.main([])
    assert reports.mock_calls == [
        mock.call.collect([]),
        mock.call.delays(html="pr_delays.html"),
        mock.call.counts(),
        mock.call.links(),
    ]


def test_update_exports_from_requested_checkout(reports, tmp_path, monkeypatch):
    repo = tmp_path / "xls"
    (repo / ".git").mkdir(parents=True)
    commit = piper.PiperCommit("123", "a" * 40, "Author", "2024-10-01T07:04:56Z")
    scan = mock.Mock(return_value=[commit])
    monkeypatch.setattr(piper, "scan_piper_commits", scan)
    update_all.main(["--piper-repo", str(repo)])
    reports.collect.assert_called_once_with([])
    scan.assert_called_once_with(repo)
    assert (tmp_path / "piper_commits.csv").read_text().splitlines()[1].startswith("123,")


def test_standalone_export_requires_source(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as error:
        piper.main([])
    assert error.value.code == 2


def test_empty_scan_preserves_existing_csv(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    output = tmp_path / "snapshot.csv"
    output.write_text("previous export\n")
    monkeypatch.setattr(piper, "scan_piper_commits", lambda repo: [])
    with pytest.raises(SystemExit, match="No Piper commits"):
        piper.main(["--repo", str(tmp_path), "--output", str(output)])
    assert output.read_text() == "previous export\n"


def test_shallow_history_preserves_existing_csv(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    output = tmp_path / "snapshot.csv"
    output.write_text("previous export\n")
    git = mock.Mock(return_value=b"true\n")
    monkeypatch.setattr(piper, "_run_git", git)
    with pytest.raises(SystemExit, match="shallow checkout"):
        piper.export_commits(tmp_path, output)
    git.assert_called_once_with(tmp_path, ["rev-parse", "--is-shallow-repository"])
    assert output.read_text() == "previous export\n"
