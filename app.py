"""
GigaMeter spatial research dashboard.

Two pages behind one password gate: the country coverage index, read from
each country's LATEST manifest, and the country audit, which slices one build
by facility-local date and app version and runs the multi-track facility
audit on Run. Audits are cached for every session in `views.common`.

Each country's LATEST build is resolved through `src.utils.ledger_store` from
`GIGAMETER_LEDGER_DIR` (default `data/spatial_confidence_ledger` under the
repository) and read as it is. Track 3 takes its pins from the same build's
pins snapshot, so the app makes no Delta Sharing call.
Access requires `password` in `.streamlit/secrets.toml` unless
`GIGAMETER_AUTH_DISABLED=1` is set for local development.
"""

import hashlib
import hmac
import os
from typing import Optional

import streamlit as st

from views.common import AUDIT_PAGE, INDEX_PAGE

AUTH_DISABLED_ENV = "GIGAMETER_AUTH_DISABLED"
AUTH_STATE_KEY = "_authenticated_digest"

st.set_page_config(
    page_title="GigaMeter spatial research",
    page_icon=":material/satellite_alt:",
    layout="wide",
    initial_sidebar_state="expanded",
)


# -------------------------------------------------------------------
# Password gate
# -------------------------------------------------------------------
def _configured_password() -> Optional[str]:
    """Return the shared password from Streamlit secrets, or None if missing/empty."""
    try:
        password = st.secrets["password"]
    except Exception:  # noqa: BLE001 - missing file, missing key, or invalid TOML fails closed
        return None
    if not isinstance(password, str) or not password.strip():
        return None
    return password


def _require_password() -> None:
    """Stop execution before navigation, data loading, or any page until authenticated."""
    if os.environ.get(AUTH_DISABLED_ENV) == "1":
        return

    configured = _configured_password()
    if configured is None:
        st.session_state.pop(AUTH_STATE_KEY, None)
        st.error(
            "Dashboard password is not configured. Add `password` to `.streamlit/secrets.toml` "
            "(see `.streamlit/secrets.toml.example`) or set `GIGAMETER_AUTH_DISABLED=1` for local development.",
            icon=":material/lock:",
        )
        st.stop()

    expected_digest = hashlib.sha256(configured.encode("utf-8")).hexdigest()
    saved_digest = st.session_state.get(AUTH_STATE_KEY)
    if isinstance(saved_digest, str) and hmac.compare_digest(saved_digest, expected_digest):
        return

    st.title("GigaMeter spatial research", anchor=False)
    col, _ = st.columns([1, 2])
    with col:
        with st.form("password_gate_form"):
            entered = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign in", type="primary", width="stretch")
        if submitted:
            if hmac.compare_digest(entered.encode("utf-8"), configured.encode("utf-8")):
                st.session_state[AUTH_STATE_KEY] = expected_digest
                st.rerun()
            st.error("Wrong password", icon=":material/error:")
    st.stop()


_require_password()

st.navigation(
    [
        st.Page(INDEX_PAGE, title="Country coverage index", icon=":material/public:", default=True),
        st.Page(AUDIT_PAGE, title="Country audit", icon=":material/fact_check:"),
    ],
    position="top",
).run()
