"""PV-4 balance code compatibility, independent of the PV-5 payment adapters."""
import hashlib

import pytest
from sqlalchemy import text

from backend.snow_app.voice_pay.ledger import LedgerError, open_preview_ledger
from backend.snow_app.voice_pay.pricing import MICRO


def test_code_never_persisted_and_wallet_survives_reopen(tmp_path):
    path = tmp_path / "wallet.db"
    store = open_preview_ledger(path)
    try:
        code = store.create_wallet()
        store.order(code, 5 * MICRO, "synthetic-order")
        # This seam takes an already verified event; no payment network or gateway is loaded.
        store.credit_verified("fake", "synthetic-order", "a" * 64, 5 * MICRO)
        with store.engine.connect() as db:
            assert (
                db.execute(text("SELECT code_hash FROM vp_wallet")).scalar_one()
                == hashlib.sha256(code.encode()).hexdigest()
            )
    finally:
        store.engine.dispose()
    assert code.encode() not in path.read_bytes()
    reopened = open_preview_ledger(path)
    try:
        assert reopened.balance(code) == {"available_micro": 5 * MICRO, "charged_micro": 0, "held_micro": 0}
        other = reopened.create_wallet()
        assert reopened.details(other) == []
        with pytest.raises(LedgerError, match="order_not_found"):
            reopened.get_order(other, "synthetic-order")
        with pytest.raises(LedgerError, match="order_conflict"):
            reopened.order(other, 5 * MICRO, "synthetic-order")
        with pytest.raises(LedgerError, match="invalid_balance_code"):
            reopened.balance("lost")
        assert code not in repr(reopened.details(code))
    finally:
        reopened.engine.dispose()
