import json
from io import BytesIO

import pytest

from streamcheck import suggestions


CASE = {
    "name": "bytewise",
    "reason": "Current checks do not cover several frames read one byte at a time.",
    "messages": 3,
    "read_size": 1,
    "ending": "partial_header",
}


def mock_model(monkeypatch, data, *, reason="stop", refusal=None):
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")

    def respond(request, timeout):
        body = json.loads(request.data)
        assert body["response_format"]["json_schema"]["strict"] is True
        prompt = body["messages"][0]["content"]
        assert "big-endian" in prompt and "Split frame" in prompt
        assert "test-only" not in prompt
        message = {"content": json.dumps(data), "refusal": refusal}
        response = {"choices": [{"finish_reason": reason, "message": message}]}
        return BytesIO(json.dumps(response).encode())

    monkeypatch.setattr(suggestions, "urlopen", respond)


def test_review_then_run_selected_only(monkeypatch, tmp_path, capsys):
    data = {"scenarios": [CASE, dict(CASE, name="other", ending="clean_eof")]}
    mock_model(monkeypatch, data)
    path = tmp_path / "review.json"
    suggestions.save(path)
    assert json.loads(path.read_text()) == data
    assert capsys.readouterr().out == ""
    monkeypatch.delenv("OPENAI_API_KEY")
    report = tmp_path / "report.md"
    report.write_text("# StreamCheck regression report\n\n| Existing coverage |\n")
    suggestions.run_approved(path, ["bytewise"], report)
    assert capsys.readouterr().out == "PASS: bytewise\n"
    text = report.read_text()
    assert "| Existing coverage |" in text
    assert "| bytewise | Current checks do not cover" in text
    assert "| other |" not in text
    suggestions.run_approved(path, ["bytewise"], report)
    assert report.read_text().count("## Approved AI scenarios") == 1
    capsys.readouterr()
    with pytest.raises(ValueError, match="select existing"):
        suggestions.run_approved(path, ["bytewise", "unknown"])
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("bad", [
    {"command": "echo unexpected"},
    {"name": "../../bad"},
    {"messages": True},
    {"messages": 9},
    {"read_size": 0},
    {"read_size": 65},
    {"ending": "python"},
    {"ending": []},
    {"reason": ""},
    {"reason": "Unsafe | Markdown <script>"},
])
def test_reject_unsafe_model_output_and_edited_files(monkeypatch, tmp_path, bad):
    data = {"scenarios": [CASE | bad]}
    mock_model(monkeypatch, data)
    path = tmp_path / "review.json"
    with pytest.raises(ValueError):
        suggestions.save(path)
    assert not path.exists()
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        suggestions.run_approved(path, ["bytewise"])


@pytest.mark.parametrize("cases", [[], [CASE, CASE], [None], [{"name": "missing"}]])
def test_invalid_lists(cases):
    with pytest.raises(ValueError):
        suggestions.validate({"scenarios": cases})


@pytest.mark.parametrize("options", [{"reason": "length"}, {"refusal": "declined"}])
def test_incomplete_response(monkeypatch, options):
    mock_model(monkeypatch, {"scenarios": [CASE]}, **options)
    with pytest.raises(ValueError, match="declined or returned"):
        suggestions.propose()


@pytest.mark.parametrize("ending", suggestions.ENDINGS)
def test_all_approved_endings(ending):
    suggestions.run_case(dict(CASE, ending=ending))


def test_mock_proposal_needs_no_key(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    path = tmp_path / "mock.json"
    suggestions.save(path, mock=True)
    case = json.loads(path.read_text())["scenarios"][0]
    assert "Current split checks" in case["reason"]
    report = tmp_path / "report.md"
    suggestions.run_approved(path, [case["name"]], report)
    assert case["reason"] in report.read_text()


def test_approved_failure_is_reported(tmp_path, monkeypatch, capsys):
    path = tmp_path / "review.json"
    path.write_text(json.dumps({"scenarios": [CASE]}))
    report = tmp_path / "report.md"

    def fail(_case):
        raise AssertionError("unexpected response")

    monkeypatch.setattr(suggestions, "run_case", fail)
    with pytest.raises(AssertionError, match="approved scenarios failed"):
        suggestions.run_approved(path, ["bytewise"], report)
    assert "FAIL - unexpected response" in report.read_text()
    assert "FAIL - unexpected response: bytewise" in capsys.readouterr().out
