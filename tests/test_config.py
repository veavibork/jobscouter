from pathlib import Path

import pytest

from jobscouter.config import ConfigError, load_config

REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"

VALID_FILTERS = """\
salary: {require_listed: true, currency: USD, min_annual: 100000}
location: {remote_only: true, countries: [US]}
titles: {include_any: [analyst], exclude_any: [sales]}
description: {exclude_any: [security clearance]}
ai_pass: {enabled: false, provider: claude-code, model: null}
"""

VALID_WATCHLIST = """\
greenhouse: [example-co]
lever: []
ashby: []
cargo: false
workday: []
"""


def write_config(tmp_path: Path, filters: str = VALID_FILTERS, watchlist: str = VALID_WATCHLIST):
    (tmp_path / "filters.yml").write_text(filters, encoding="utf-8")
    (tmp_path / "watchlist.yml").write_text(watchlist, encoding="utf-8")
    return tmp_path


def test_shipped_example_config_loads():
    cfg = load_config(REPO_CONFIG)
    assert cfg.filters.salary.min_annual == 100000
    assert cfg.filters.ai_pass.enabled is False
    assert (cfg.watchlist.greenhouse, cfg.watchlist.lever, cfg.watchlist.ashby) == (
        ["gitlab"],
        ["spotify"],
        ["openai"],
    )
    assert cfg.filters.ai_pass.question == "Based on the profile, should this person apply?"


def test_valid_config_loads(tmp_path):
    cfg = load_config(write_config(tmp_path))
    assert cfg.filters.location.countries == ["US"]
    assert cfg.filters.titles.exclude_any == ["sales"]
    assert cfg.watchlist.cargo is False


def test_empty_files_use_defaults(tmp_path):
    cfg = load_config(write_config(tmp_path, filters="", watchlist=""))
    assert cfg.filters.salary.require_listed is True
    assert cfg.filters.ai_pass.enabled is False
    assert cfg.watchlist.greenhouse == []
    assert cfg.filters.ai_pass.question == "Based on the profile, should this person apply?"
    assert cfg.notes == []


def test_old_digest_section_is_a_note_not_an_error(tmp_path):
    cfg = load_config(write_config(tmp_path, filters=VALID_FILTERS + "digest: {max_items: 50}\n"))
    assert cfg.filters.salary.min_annual == 100000
    assert cfg.notes == ["filters.yml: the digest section is no longer used; you can delete it"]


def test_smartrecruiters_is_off_by_default(tmp_path):
    assert load_config(write_config(tmp_path)).watchlist.use_smartrecruiters is False
    on = VALID_WATCHLIST + "use_smartrecruiters: true\n"
    assert load_config(write_config(tmp_path, watchlist=on)).watchlist.use_smartrecruiters


def test_other_unknown_sections_are_still_errors(tmp_path):
    with pytest.raises(ConfigError, match="digests"):
        load_config(write_config(tmp_path, filters=VALID_FILTERS + "digests: {}\n"))


def test_missing_file_names_the_file(tmp_path):
    (tmp_path / "filters.yml").write_text(VALID_FILTERS, encoding="utf-8")
    with pytest.raises(ConfigError, match="watchlist.yml: file not found"):
        load_config(tmp_path)


def test_bad_yaml_is_reported(tmp_path):
    with pytest.raises(ConfigError, match="filters.yml: not valid YAML"):
        load_config(write_config(tmp_path, filters="salary: [unclosed"))


def test_top_level_must_be_mapping(tmp_path):
    with pytest.raises(ConfigError, match="top level must be a mapping"):
        load_config(write_config(tmp_path, watchlist="- just\n- a list\n"))


def test_unknown_key_is_rejected(tmp_path):
    bad = VALID_FILTERS.replace("min_annual", "min_anual")
    with pytest.raises(ConfigError, match=r"salary\.min_anual"):
        load_config(write_config(tmp_path, filters=bad))


def test_unknown_source_is_rejected(tmp_path):
    with pytest.raises(ConfigError, match="linkedin"):
        load_config(write_config(tmp_path, watchlist=VALID_WATCHLIST + "linkedin: [x]\n"))


@pytest.mark.parametrize(
    ("old", "new", "where"),
    [
        ("min_annual: 100000", "min_annual: -1", "salary.min_annual"),
        ("currency: USD", "currency: usd", "salary.currency"),
        ("countries: [US]", "countries: [USA]", "location.countries.0"),
        ("provider: claude-code", "provider: madeup", "ai_pass.provider"),
        ("provider: claude-code", "provider: github-models", "ai_pass.provider"),
        ("model: null", "model: '  '", "ai_pass.model"),
        ("model: null", "model: --dangerously-skip-permissions", "ai_pass.model"),
        ("model: null", "model: 'haiku & calc'", "ai_pass.model"),
        ("include_any: [analyst]", "include_any: ['  ']", "titles.include_any.0"),
    ],
)
def test_bad_values_are_rejected(tmp_path, old, new, where):
    bad = VALID_FILTERS.replace(old, new)
    assert bad != VALID_FILTERS
    with pytest.raises(ConfigError, match=rf"filters\.yml: .*\n.*{where.replace('.', r'\.')}"):
        load_config(write_config(tmp_path, filters=bad))


def test_all_problems_reported_at_once(tmp_path):
    bad = VALID_FILTERS.replace("min_annual: 100000", "min_annual: -1").replace(
        "currency: USD", "currency: usd"
    )
    with pytest.raises(ConfigError, match="2 problem") as info:
        load_config(write_config(tmp_path, filters=bad))
    assert "salary.min_annual" in str(info.value)
    assert "salary.currency" in str(info.value)


@pytest.mark.parametrize("slug", ["../etc", "a/b", "has space", "", "-leading", "a?b=c"])
def test_unsafe_slugs_are_rejected(tmp_path, slug):
    watchlist = VALID_WATCHLIST.replace("[example-co]", f"['{slug}']")
    with pytest.raises(ConfigError, match=r"greenhouse\.0"):
        load_config(write_config(tmp_path, watchlist=watchlist))


@pytest.mark.parametrize("slug", ["example-co", "Example_Co", "acme.inc", "a1"])
def test_normal_slugs_are_accepted(tmp_path, slug):
    watchlist = VALID_WATCHLIST.replace("[example-co]", f"['{slug}']")
    assert load_config(write_config(tmp_path, watchlist=watchlist)).watchlist.greenhouse == [slug]


def test_ai_model_can_be_named(tmp_path):
    ok = VALID_FILTERS.replace("model: null", "model: claude-haiku-5-5")
    cfg = load_config(write_config(tmp_path, filters=ok))
    assert cfg.filters.ai_pass.model == "claude-haiku-5-5"


@pytest.mark.parametrize("model", ["haiku", "sonnet", "claude-haiku-5-5", "claude-sonnet-5-5[1m]"])
def test_ai_model_names_and_aliases_are_accepted(tmp_path, model):
    ok = VALID_FILTERS.replace("model: null", f"model: '{model}'")
    assert load_config(write_config(tmp_path, filters=ok)).filters.ai_pass.model == model


def test_ai_model_defaults_to_claude_code_default(tmp_path):
    assert load_config(write_config(tmp_path)).filters.ai_pass.model is None


def test_base_url_is_no_longer_accepted(tmp_path):
    bad = VALID_FILTERS.replace("model: null", "model: null, base_url: 'https://x.example'")
    with pytest.raises(ConfigError, match="base_url"):
        load_config(write_config(tmp_path, filters=bad))


@pytest.mark.parametrize(
    ("old", "new", "where"),
    [
        ("currency: USD", "currency: EUR", "salary.currency"),
        ("countries: [US]", "countries: [CA]", "location.countries"),
        ("countries: [US]", "countries: [US, MX]", "location.countries"),
    ],
)
def test_non_us_settings_are_rejected(tmp_path, old, new, where):
    bad = VALID_FILTERS.replace(old, new)
    with pytest.raises(ConfigError, match=rf"(?s){where.replace('.', r'\.')}.*US only.*ADR 0004"):
        load_config(write_config(tmp_path, filters=bad))


def test_empty_countries_means_any_location(tmp_path):
    ok = VALID_FILTERS.replace("countries: [US]", "countries: []")
    assert load_config(write_config(tmp_path, filters=ok)).filters.location.countries == []


def test_workday_user_agent_is_off_by_default(tmp_path):
    assert load_config(write_config(tmp_path)).watchlist.workday_user_agent is None


def test_workday_user_agent_is_read(tmp_path):
    agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36"
    watchlist = VALID_WATCHLIST + f"workday_user_agent: '{agent}'\n"
    config = load_config(write_config(tmp_path, watchlist=watchlist))
    assert config.watchlist.workday_user_agent == agent


@pytest.mark.parametrize("agent", ['""', '"a\\nb"', '"\\t"', '"é"', "'" + "x" * 301 + "'"])
def test_bad_workday_user_agents_are_refused(tmp_path, agent):
    watchlist = VALID_WATCHLIST + f"workday_user_agent: {agent}\n"
    with pytest.raises(ConfigError, match="workday_user_agent"):
        load_config(write_config(tmp_path, watchlist=watchlist))
