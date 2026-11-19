from __future__ import annotations

from processforge import config
from processforge.cli import main

DEMO_ID = "proj-demo-blend"


def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("PROCESSFORGE_HOME", str(tmp_path))
    config.get_settings(refresh=True)


def test_cli_demo_export_import(tmp_path, monkeypatch, capsys):
    _isolate(tmp_path, monkeypatch)
    assert main(["demo", "--save"]) == 0
    capsys.readouterr()

    out = tmp_path / "demo.json"
    assert main(["export", DEMO_ID, "--format", "json", "--out", str(out)]) == 0
    assert out.exists() and out.read_text().strip().startswith("{")

    assert main(["export", DEMO_ID, "--format", "svg"]) == 0
    assert "<svg" in capsys.readouterr().out

    assert main(["import", str(out)]) == 0
    assert "imported" in capsys.readouterr().out


def test_cli_export_pdf_requires_out(tmp_path, monkeypatch, capsys):
    _isolate(tmp_path, monkeypatch)
    main(["demo", "--save"])
    capsys.readouterr()
    assert main(["export", DEMO_ID, "--format", "pdf"]) == 1  # binary needs --out
    assert "required" in capsys.readouterr().err


def test_cli_export_unknown_project(tmp_path, monkeypatch, capsys):
    _isolate(tmp_path, monkeypatch)
    assert main(["export", "nope", "--format", "json"]) == 1
    assert "error" in capsys.readouterr().err
