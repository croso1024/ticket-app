import pytest

from app.config import ConfigError, Settings, load_settings

REQUIRED = {
    "PAYMENT_CALLBACK_URL": "http://gateway/api/v1/payments/callback",
    "PAYMENT_CALLBACK_SECRET": "test-secret",
}

RATE_NAMES = [
    "PAYMENT_FAILURE_RATE",
    "PAYMENT_DUPLICATE_RATE",
    "PAYMENT_CALLBACK_LOSS_RATE",
    "PAYMENT_REFUND_FAILURE_RATE",
]


def test_defaults_match_design():
    assert load_settings(REQUIRED) == Settings(
        callback_url="http://gateway/api/v1/payments/callback",
        callback_secret="test-secret",
        log_database_url=None,
        failure_rate=10,
        callback_delay_min_ms=500,
        callback_delay_max_ms=2000,
        duplicate_rate=5,
        callback_loss_rate=0,
        refund_failure_rate=0,
    )


def test_every_variable_is_read():
    settings = load_settings(
        REQUIRED
        | {
            "PAYMENT_FAILURE_RATE": "1",
            "PAYMENT_CALLBACK_DELAY_MIN_MS": "2",
            "PAYMENT_CALLBACK_DELAY_MAX_MS": "3",
            "PAYMENT_DUPLICATE_RATE": "4",
            "PAYMENT_CALLBACK_LOSS_RATE": "5",
            "PAYMENT_REFUND_FAILURE_RATE": "6",
            "PAYMENT_LOG_DATABASE_URL": "postgresql://logger@db/ticket",
        }
    )
    assert settings.failure_rate == 1
    assert settings.callback_delay_min_ms == 2
    assert settings.callback_delay_max_ms == 3
    assert settings.duplicate_rate == 4
    assert settings.callback_loss_rate == 5
    assert settings.refund_failure_rate == 6
    assert settings.log_database_url == "postgresql://logger@db/ticket"


def test_empty_optional_values_are_treated_as_unset():
    settings = load_settings(
        REQUIRED | {"PAYMENT_FAILURE_RATE": "", "PAYMENT_LOG_DATABASE_URL": ""}
    )
    assert settings.failure_rate == 10
    assert settings.log_database_url is None


@pytest.mark.parametrize("name", RATE_NAMES)
@pytest.mark.parametrize("value", ["0", "100"])
def test_rate_boundaries_are_accepted(name, value):
    load_settings(REQUIRED | {name: value})


@pytest.mark.parametrize("name", RATE_NAMES)
@pytest.mark.parametrize("value", ["-1", "101", "10.5", "abc", "1_0"])
def test_invalid_rate_is_rejected(name, value):
    with pytest.raises(ConfigError, match=name):
        load_settings(REQUIRED | {name: value})


@pytest.mark.parametrize("name", ["PAYMENT_CALLBACK_DELAY_MIN_MS", "PAYMENT_CALLBACK_DELAY_MAX_MS"])
@pytest.mark.parametrize("value", ["-1", "1.5", "abc"])
def test_invalid_delay_is_rejected(name, value):
    with pytest.raises(ConfigError, match=name):
        load_settings(REQUIRED | {name: value})


def test_delay_minimum_may_equal_but_not_exceed_maximum():
    def delays(minimum: str, maximum: str) -> dict[str, str]:
        return REQUIRED | {
            "PAYMENT_CALLBACK_DELAY_MIN_MS": minimum,
            "PAYMENT_CALLBACK_DELAY_MAX_MS": maximum,
        }

    load_settings(delays("100", "100"))
    with pytest.raises(ConfigError, match="不可大於"):
        load_settings(delays("101", "100"))
    # 只設定最小值，且超過最大值的預設值
    with pytest.raises(ConfigError, match="不可大於"):
        load_settings(REQUIRED | {"PAYMENT_CALLBACK_DELAY_MIN_MS": "2001"})


@pytest.mark.parametrize("name", list(REQUIRED))
@pytest.mark.parametrize("value", [None, "", "  "])
def test_required_values(name, value):
    environ = {key: val for key, val in REQUIRED.items() if key != name}
    if value is not None:
        environ[name] = value
    with pytest.raises(ConfigError, match=f"{name} 為必填"):
        load_settings(environ)


@pytest.mark.parametrize(
    "value", ["gateway/callback", "ftp://gateway/x", "http://", "http://g:port/"]
)
def test_invalid_callback_url(value):
    with pytest.raises(ConfigError, match="PAYMENT_CALLBACK_URL"):
        load_settings(REQUIRED | {"PAYMENT_CALLBACK_URL": value})


def test_all_problems_are_reported_together():
    with pytest.raises(ConfigError) as error:
        load_settings({"PAYMENT_FAILURE_RATE": "101"})
    assert len(error.value.problems) == 3


def test_repr_hides_sensitive_values():
    settings = load_settings(
        REQUIRED | {"PAYMENT_LOG_DATABASE_URL": "postgresql://logger:db-password@db/ticket"}
    )
    assert "test-secret" not in repr(settings)
    assert "db-password" not in repr(settings)
