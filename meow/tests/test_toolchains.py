"""The toolchain registry: one entry per language, everything else derived from it."""
import pytest

import command_tools
import config
import guardrails
import languages
import orchestrator
import sandbox
import toolchains
from command_tools import split_command


def parts(command):
    return split_command(command, posix=True)


def test_no_program_belongs_to_two_toolchains():
    seen = [p for t in toolchains.TOOLCHAINS.values() for p in t.programs]
    assert len(seen) == len(set(seen))


def test_every_toolchain_is_wired_into_the_sandbox():
    assert set(sandbox.DOCKERFILES) == set(toolchains.TOOLCHAINS)
    assert set(sandbox.PROGRAM_TOOLCHAINS) == set(command_tools.ALLOWED_PROGRAMS)
    for name in toolchains.TOOLCHAINS:
        assert sandbox.image_name(name).startswith(f"meow-{name}:")


@pytest.mark.parametrize("program, name", [
    ("ruby", "ruby"), ("bundle", "ruby"), ("rake", "ruby"), ("rspec", "ruby"), ("gem", "ruby"),
    ("php", "php"), ("composer", "php"), ("phpunit", "php"), ("dotnet", "dotnet"),
    ("make", "cpp"), ("cmake", "cpp"), ("ctest", "cpp"), ("gcc", "cpp"), ("g++", "cpp"),
    ("java", "maven"), ("javac", "maven"),
])
def test_new_programs_map_to_their_toolchain(program, name):
    assert sandbox.toolchain_for(program) == name
    assert command_tools.command_rejection_reason(f"{program} --version") is None


@pytest.mark.parametrize("command, expected", [
    ("bundle install", True), ("bundle update rails", True), ("bundle exec rspec", False), ("gem install rake", True),
    ("gem list", False), ("rake test", False), ("ruby app.rb", False),
    ("composer install", True), ("composer require x/y", True), ("composer test", False), ("php index.php", False),
    ("dotnet restore", True), ("dotnet add package Foo", True), ("dotnet test", False), ("dotnet build", False),
    ("make", False), ("cmake --build .", False), ("ctest", False), ("gcc main.c", False),
    ("javac Main.java", False), ("java Main", False),
])
def test_only_dependency_installs_get_network(monkeypatch, command, expected):
    monkeypatch.setattr(config, "SANDBOX_NETWORK", "installs")
    assert sandbox.needs_network(parts(command)) is expected


@pytest.mark.parametrize("command", [
    "rspec", "rspec spec/a_spec.rb", "rake test", "rake spec", "bundle exec rspec", "bundle exec rake test",
    "phpunit", "composer test", "composer run test", "composer run-script test", "dotnet test", "ctest",
    "make test", "make check", "pytest", "npm test", "cargo test", "go test ./...", "mvn verify",
])
def test_these_run_tests(command):
    assert orchestrator._ran_tests(command)


@pytest.mark.parametrize("command", [
    "bundle install", "rake", "rake build", "bundle exec rails server", "composer install", "php index.php",
    "dotnet build", "dotnet restore", "make", "make clean", "cmake .", "gcc main.c", "gem install x", "javac A.java",
])
def test_these_do_not_run_tests(command):
    assert not orchestrator._ran_tests(command)


@pytest.mark.parametrize("command", [
    'node -e "1"', "node --eval 1", "node --eval=1", "node -p 1", "node -pe 1", "node - ",
    "node -r dotenv/config -e 1", "node --require x -p 1",
    'ruby -e "puts 1"', "ruby -ne 1", "ruby -pe 1", "ruby -W0 -e 1", "ruby -I lib -e 1", "ruby -",
    'php -r "echo 1;"', "php -d display_errors=1 -r x", "php -B x",
])
def test_inline_code_is_refused(command):
    assert command_tools.command_rejection_reason(command)


@pytest.mark.parametrize("command", [
    "node app.js", "node app.js -e production", "node app.js -p 3000", "node --max-old-space-size=4096 app.js",
    "node -r dotenv/config app.js", "ruby app.rb", "ruby -Itest test/a_test.rb", "ruby -rset app.rb",
    "ruby app.rb -e dev", "php index.php", "php -d display_errors=1 index.php", "php index.php -r x",
])
def test_scripts_and_their_arguments_are_allowed(command):
    assert command_tools.command_rejection_reason(command) is None


@pytest.mark.parametrize("command", [
    "composer global require x/y", "composer create-project a/b", "dotnet tool install x", "dotnet nuget push x",
    "gem push x.gem", "npm exec x", "cargo install x", "go install x",
])
def test_fetch_and_run_or_publish_commands_stay_blocked(command):
    assert command_tools.command_rejection_reason(command)


def test_python_c_is_still_refused():
    assert command_tools.command_rejection_reason('python -c "1"')


def test_dependencies_survive_between_runs_where_the_language_needs_it(tmp_path):
    ruby = sandbox.build_command(tmp_path, ["bundle", "install"], "n", "ruby", "img", True)
    assert any(a.endswith(":/usr/local/bundle") for a in ruby)
    php = sandbox.build_command(tmp_path, ["composer", "install"], "n", "php", "img", True)
    assert "meow-cache-composer:/cache/composer" in php
    dotnet = sandbox.build_command(tmp_path, ["dotnet", "restore"], "n", "dotnet", "img", True)
    assert "meow-cache-nuget:/cache/nuget" in dotnet and "NUGET_PACKAGES=/cache/nuget" in dotnet


def test_composer_is_offline_unless_installing():
    assert sandbox.env_for("php", False)["COMPOSER_DISABLE_NETWORK"] == "1"
    assert "COMPOSER_DISABLE_NETWORK" not in sandbox.env_for("php", True)


def test_a_cpp_build_gets_no_dependency_volumes(tmp_path):
    cmd = sandbox.build_command(tmp_path, ["make"], "n", "cpp", "img", False)
    assert "--network" in cmd and cmd[cmd.index("--network") + 1] == "none"
    assert not any(":/cache/" in a for a in cmd)


def test_the_prompt_names_every_languages_install_command():
    for hint in ("pip install -r requirements.txt", "npm install", "bundle install", "composer install", "dotnet restore"):
        assert hint in orchestrator.SYSTEM_PROMPT


def test_policy_does_not_report_command_words_as_names():
    import policy
    assert {"bundle", "composer", "dotnet", "rspec"} <= policy.SUBCOMMANDS


ZIG = "/// adds\nfn add(a: i32, b: i32) i32 {\n    return a + b;\n}\n"
SOL = "contract C {\n    function total(uint a) public pure returns (uint) {\n        return a;\n    }\n}\n"


def test_zig_and_solidity_functions_are_found():
    assert [s.name for s in languages.function_spans("a.zig", ZIG)] == ["add"]
    assert [s.name for s in languages.function_spans("a.sol", SOL)] == ["total"]


def test_elixir_and_julia_comments_are_known():
    assert languages.known("a.ex") and languages.known("a.jl")
    assert languages.code_only("# note\nx = 1\n", "a.ex").strip() == "x = 1"
