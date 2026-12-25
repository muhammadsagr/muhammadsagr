import pytest

from core.redact import MASK, redact, redact_named


@pytest.mark.parametrize(
    "text",
    [
        "password = 'S3cret'",
        "v_PASSWORD := 'S3cret'",
        "'Provider=X;User=u;PWD=S3cret;'",
        "'host=h;password=S3cret'",
        "create user u identified by S3cret",
        'alter user u IDENTIFIED BY "S3cret"',
        "https://user:S3cret@host/path",
        "sqlplus scott/S3cret@orcl",
        "api_key='S3cret'",
    ],
)
def test_credentials_are_masked(text):
    assert "S3cret" not in redact(text)
    assert MASK in redact(text)


@pytest.mark.parametrize(
    "text",
    [
        "IIF(PASSWORD = OLD_PASSWORD, 1, 0)",
        "PWD_DATE > SYSDATE",
        "A / B",
        "connect_flag = 1",
        "'https://example.test/path'",
        "",
    ],
)
def test_ordinary_text_is_unchanged(text):
    assert redact(text) == text


def test_named_values():
    assert redact_named("Connection Password", "S3cret") == MASK
    assert redact_named("Connection Password", "") == ""
    assert redact_named("Filter Condition", "A > 0") == "A > 0"
