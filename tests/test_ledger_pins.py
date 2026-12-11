"""DeltaPinsStore tests. Offline: a fake gigaspatial store and an injected `get_table_version`."""

from types import SimpleNamespace

import pandas as pd
import pytest
import requests

from src.utils.ledger_pins import DeltaPinsStore, DeltaUnavailableError, PinsTableMissingError

COUNTRY_A = "QQA"
PINS = pd.DataFrame({"school_id_giga": ["school-a1"], "latitude": [10.0], "longitude": [20.0]})


class FakeGigaspatialStore:
    config = SimpleNamespace(profile_file="/profiles/synthetic.share", share_name="share",
                             schema_name="schools")

    def __init__(self, error: Exception = None) -> None:
        self.error = error

    def load_table(self, table_name: str, use_cache=None) -> pd.DataFrame:
        if self.error is not None:
            raise self.error
        return PINS.copy()


def _http_error(status: int) -> requests.HTTPError:
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(f"{status} from the share", response=response)


def _raises(error: Exception):
    def get_table_version(url: str) -> int:
        raise error

    return get_table_version


def test_table_version_asks_for_the_country_table_in_the_configured_share():
    urls = []
    store = DeltaPinsStore(
        FakeGigaspatialStore(), get_table_version=lambda url: urls.append(url) or 12
    )

    assert store.table_version(COUNTRY_A) == 12
    assert urls == ["/profiles/synthetic.share#share.schools.QQA"]


NO_VERSION = {
    "no version header": LookupError("Missing delta-table-version header"),
    "version endpoint not found": _http_error(404),
    "version endpoint not allowed": _http_error(405),
    "version endpoint not implemented": _http_error(501),
}


@pytest.mark.parametrize("error", NO_VERSION.values(), ids=NO_VERSION.keys())
def test_a_server_that_reports_no_version_gives_none(error):
    store = DeltaPinsStore(FakeGigaspatialStore(), get_table_version=_raises(error))

    assert store.table_version(COUNTRY_A) is None
    pd.testing.assert_frame_equal(store.load_table(COUNTRY_A), PINS)


def test_load_table_returns_the_table_as_delta_holds_it():
    store = DeltaPinsStore(FakeGigaspatialStore(), get_table_version=lambda url: 1)

    pd.testing.assert_frame_equal(store.load_table(COUNTRY_A), PINS)


RUN_FAILURES = {
    "connection refused": requests.ConnectionError("connection refused"),
    "timeout": requests.Timeout("read timed out"),
    "token rejected": _http_error(401),
    "access denied": _http_error(403),
    "server error": _http_error(503),
}


@pytest.mark.parametrize("error", RUN_FAILURES.values(), ids=RUN_FAILURES.keys())
def test_unreachable_or_refused_delta_is_a_run_failure(error):
    version_store = DeltaPinsStore(FakeGigaspatialStore(), get_table_version=_raises(error))
    load_store = DeltaPinsStore(FakeGigaspatialStore(error), get_table_version=lambda url: 1)

    with pytest.raises(DeltaUnavailableError):
        version_store.table_version(COUNTRY_A)
    with pytest.raises(DeltaUnavailableError):
        load_store.load_table(COUNTRY_A)


def test_a_missing_table_is_a_country_failure_on_load():
    store = DeltaPinsStore(
        FakeGigaspatialStore(_http_error(404)), get_table_version=_raises(_http_error(404))
    )

    assert store.table_version(COUNTRY_A) is None
    with pytest.raises(PinsTableMissingError, match=COUNTRY_A):
        store.load_table(COUNTRY_A)


def test_other_errors_pass_through_unchanged():
    store = DeltaPinsStore(
        FakeGigaspatialStore(), get_table_version=_raises(KeyError("bearerToken"))
    )

    with pytest.raises(KeyError):
        store.table_version(COUNTRY_A)
