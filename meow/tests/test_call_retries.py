import pytest

from evals import runner


def flaky(failures):
    calls = {"n": 0}

    def llm(history, tools=None):
        calls["n"] += 1
        if calls["n"] <= failures:
            raise RuntimeError("Error code: 429 - Too Many Requests")
        yield "ok"

    return llm, calls


def test_a_429_is_retried_in_place(monkeypatch):
    monkeypatch.setattr(runner, "CALL_RETRIES", 2)
    llm, calls = flaky(1)
    state = {"waited": 0.0}
    waits = []

    pieces = list(runner._with_call_retries(llm, [], None, state, sleep=waits.append))

    assert pieces == ["ok"]
    assert calls["n"] == 2
    assert waits == [runner.CALL_BACKOFF]
    assert state["waited"] == runner.CALL_BACKOFF


def test_the_wait_grows_with_each_retry(monkeypatch):
    monkeypatch.setattr(runner, "CALL_RETRIES", 3)
    llm, _ = flaky(2)
    waits = []

    list(runner._with_call_retries(llm, [], None, {"waited": 0.0}, sleep=waits.append))

    assert waits == [runner.CALL_BACKOFF, runner.CALL_BACKOFF * 2]


def test_it_gives_up_after_the_retry_limit(monkeypatch):
    monkeypatch.setattr(runner, "CALL_RETRIES", 1)
    llm, calls = flaky(5)

    with pytest.raises(RuntimeError):
        list(runner._with_call_retries(llm, [], None, {"waited": 0.0}, sleep=lambda s: None))

    assert calls["n"] == 2


def test_other_errors_are_not_retried(monkeypatch):
    monkeypatch.setattr(runner, "CALL_RETRIES", 3)
    waits = []

    def llm(history, tools=None):
        raise ValueError("bad request")
        yield

    with pytest.raises(ValueError):
        list(runner._with_call_retries(llm, [], None, {"waited": 0.0}, sleep=waits.append))

    assert waits == []


def test_it_does_not_retry_once_output_has_started(monkeypatch):
    monkeypatch.setattr(runner, "CALL_RETRIES", 3)
    waits = []

    def llm(history, tools=None):
        yield "partial"
        raise RuntimeError("429 Too Many Requests")

    with pytest.raises(RuntimeError):
        list(runner._with_call_retries(llm, [], None, {"waited": 0.0}, sleep=waits.append))

    assert waits == []