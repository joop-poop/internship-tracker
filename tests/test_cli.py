import os

from tracker import cli


def test_setup_writes_private_env_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: "sk-test-123")
    monkeypatch.setattr("builtins.input", lambda prompt: "Jasper")
    assert cli.main(["setup"]) == 0
    text = (tmp_path / ".env").read_text()
    assert "ANTHROPIC_API_KEY='sk-test-123'" in text
    assert "TRACKER_NAME='Jasper'" in text
    assert oct(os.stat(tmp_path / ".env").st_mode & 0o777) == "0o600"


def test_sync_without_credentials_points_to_setup(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    assert cli.main(["sync"]) == 1
    assert "tracker setup" in capsys.readouterr().out
