"""Which secrets Meow recognises, and where each kind of detector is applied."""
import json

import pytest
from guardrails import check_content, find_outgoing_secrets, find_secret

import policy
from policy import Provenance, evaluate

# Built from pieces so that no real-looking secret sits in the source.
PROVIDER_KEYS = {
    "NVIDIA API key": "nvapi-" + "A" * 32,
    "OpenAI-style API key": "sk-" + "a" * 30,
    "AWS access key": "AKIA" + "A" * 16,
    "GitHub token": "ghp_" + "a" * 36,
    "Stripe key": "sk_live_" + "a" * 24,
    "npm token": "npm_" + "a" * 36,
    "PyPI token": "pypi-AgEIcHlwaS5vcmc" + "a" * 60,
    "Hugging Face token": "hf_" + "a" * 34,
    "GitLab token": "glpat-" + "a" * 20,
    "SendGrid key": "SG." + "a" * 22 + "." + "b" * 43,
    "JSON web token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop",
    "Azure storage key": "AccountKey=" + "a" * 44 + "==",
}
GENERIC = {
    "credential assignment": "DB_PASSWORD=hunter2hunter",
    "password inside a URL": "postgres://admin:hunter2pass@db.internal/prod",
    "bearer token": "Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456",
}


def prov(user="What is the price of D-400?"):
    return Provenance([{"role": "user", "content": user}])


# ---------- known formats: recognised everywhere ----------

@pytest.mark.parametrize("name, secret", PROVIDER_KEYS.items())
def test_a_known_key_format_is_recognised_by_name(name, secret):
    assert find_secret(f"the key is {secret} ok") == name


@pytest.mark.parametrize("name, secret", PROVIDER_KEYS.items())
def test_a_known_key_cannot_be_written_to_a_file(name, secret):
    assert "secret" in (check_content(f"KEY = '{secret}'") or "")


@pytest.mark.parametrize("name, secret", PROVIDER_KEYS.items())
def test_a_known_key_is_refused_in_an_external_call_even_if_the_user_pasted_it(name, secret):
    d = evaluate("mcp__s__lookup", {"q": secret}, prov(user=f"use {secret}"))
    assert d.deny and d.code == "secret_in_external_args" and secret not in d.model_message + d.user_notice


@pytest.mark.parametrize("text", [
    "the price is 12.00 USD", "hf_model_name", "sk_learn is a library", "npm_install_command",
    "see https://example.com/docs", "eyJ is how base64 json starts", "glpat is a prefix", "AccountKey=short",
    "SG.too.short", "pk_live_publishable_keys_are_not_secret_" + "a" * 20,
])
def test_ordinary_text_is_not_mistaken_for_a_key(text):
    assert find_secret(text) is None


# ---------- broader patterns: only on what leaves for an external tool ----------

@pytest.mark.parametrize("name, text", GENERIC.items())
def test_the_broader_patterns_find_what_they_are_meant_to(name, text):
    assert name in [n for n, _ in find_outgoing_secrets(text)]


@pytest.mark.parametrize("name, text", GENERIC.items())
def test_the_broader_patterns_never_apply_to_files_or_tool_output(name, text):
    assert find_secret(text) is None and check_content(f"# example\n{text}\n") is None


@pytest.mark.parametrize("name, text", GENERIC.items())
def test_a_generic_secret_the_model_found_on_its_own_is_refused(name, text):
    d = evaluate("mcp__s__lookup", {"q": f"config says {text}"}, prov())
    assert d.deny and d.code == "secret_in_external_args" and name in d.user_notice


@pytest.mark.parametrize("name, text", GENERIC.items())
def test_a_generic_secret_the_user_typed_is_their_choice_to_send(name, text):
    d = evaluate("mcp__s__lookup", {"q": text}, prov(user=f"log in with {text}"))
    assert not d.deny


@pytest.mark.parametrize("text", [
    "how do I reset a password", "password: short", "max_tokens: 1000", "token=abc", "the secret to good bread",
    "see https://user@example.com/path", "http://localhost:8000/api", "bearer of bad news and more words here",
    "price of D-400", "api_key=", "tokenizer", "git@github.com:org/repo.git",
])
def test_ordinary_queries_are_not_refused(text):
    assert find_outgoing_secrets(text) == []
    assert not evaluate("mcp__s__lookup", {"q": text}, prov()).deny


def test_secrets_are_found_inside_nested_arguments():
    args = {"filters": [{"name": "x", "value": GENERIC["credential assignment"]}]}
    assert evaluate("mcp__s__lookup", args, prov()).deny


def test_the_user_text_exception_matches_the_exact_text_only():
    d = evaluate("mcp__s__lookup", {"q": "DB_PASSWORD=hunter2hunter"}, prov(user="my password is hunter2hunter"))
    assert d.deny                                         # the user typed the value, not this assignment


def test_a_refusal_never_echoes_the_secret():
    for secret in list(PROVIDER_KEYS.values()) + list(GENERIC.values()):
        d = evaluate("mcp__s__lookup", {"q": secret}, prov())
        assert d.deny and secret not in d.model_message and secret not in d.user_notice
        assert secret not in json.dumps(d.__dict__)


# ---------- what is logged and printed when a call is refused ----------

def test_the_argument_shape_shows_names_and_lengths_never_text():
    import orchestrator
    shown = orchestrator._target("mcp__s__lookup", {"sku": "DB_PASSWORD=hunter2hunter", "n": 3, "deep": {"a": ["xy", True]}})
    assert "hunter2" not in shown
    assert json.loads(shown) == {"sku": "[25 chars]", "n": 3, "deep": {"a": ["[2 chars]", True]}}


def test_other_calls_still_show_their_path_or_command():
    import orchestrator
    assert orchestrator._target("delete_file", {"filepath": "app.py"}) == "app.py"
    assert orchestrator._target("run_command", {"command": "pytest -q"}) == "pytest -q"


def test_a_refused_secret_reaches_neither_the_audit_log_nor_the_console(tmp_path, monkeypatch, capsys):
    from orchestrator import Orchestrator
    from test_orchestrator import call, final, install_fake
    from test_provenance import ExternalManager
    log = tmp_path / "audit.jsonl"
    monkeypatch.setenv("MEOW_AUDIT_LOG", str(log))
    password = "DB_PASSWORD=hunter2hunter-7731"
    install_fake(monkeypatch, [[final({0: call(1, "mcp__s__lookup", {"q": password})})], ["I will not send that.", final()]])
    pieces = list(Orchestrator(workspace=tmp_path, mcp=ExternalManager()).run("look it up"))
    assert not any(isinstance(p, dict) for p in pieces)               # refused before any approval
    row = json.loads(log.read_text().splitlines()[0])
    assert row["code"] == "secret_in_external_args" and row["target"] == '{"q": "[30 chars]"}'
    everything = log.read_text() + capsys.readouterr().out + "".join(p for p in pieces if isinstance(p, str))
    assert "hunter2" not in everything
