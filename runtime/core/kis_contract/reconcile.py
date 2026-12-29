"""KIS pagination and reconciliation mixin preserving real TTTC0081R cancel semantics."""

from __future__ import annotations

from typing import Callable
from runtime.core import ledger as approval_ledger
from runtime.core.kis_contract.builders import _nonneg_int
from runtime.core.swing_replay import reconcile_exit

from datetime import datetime
from typing import Any

from runtime.core.kis_contract.builders import (
    ContractViolationError,
    PaginationStalledError,
    ReconciliationRegressionError,
    build_balance_request,
    build_daily_fills_request,
)


class ReconciliationMixin:
    """Pagination helpers and idempotent broker fills/balance reconciliation."""

    def _paginate(self, builder: Callable[..., dict], list_key: str) -> list[dict]:
        rows: list[dict] = []
        seen_cursors: set[tuple[str, str]] = set()
        fk100, nk100, tr_cont = "", "", ""
        for _page in range(self.max_pages):
            req = builder(fk100=fk100, nk100=nk100, tr_cont=tr_cont)
            resp = self._call_transport(req)
            if resp.get("rt_cd") != "0":
                raise ContractViolationError(f"query failed with rt_cd={resp.get('rt_cd')}: {resp.get('msg_cd')}")
            page_rows = resp.get(list_key)
            if not isinstance(page_rows, list):
                raise ContractViolationError(f"expected list in response.{list_key}")
            rows.extend(page_rows)
            resp_cont = str(resp.get("tr_cont") or "").strip()
            if resp_cont not in {"F", "M"}:
                return rows
            next_fk = str(resp.get("ctx_area_fk100", resp.get("CTX_AREA_FK100", "")))
            next_nk = str(resp.get("ctx_area_nk100", resp.get("CTX_AREA_NK100", "")))
            cursor = (next_fk, next_nk)
            if not (next_fk or next_nk) or cursor in seen_cursors:
                raise PaginationStalledError(f"pagination cursor stalled with tr_cont={resp_cont}: {cursor}")
            seen_cursors.add(cursor)
            fk100, nk100, tr_cont = next_fk, next_nk, "N"
        raise PaginationStalledError(f"pagination exceeded max_pages={self.max_pages}")

    def fetch_all_daily_fills(self, start_date: str, end_date: str) -> list[dict]:
        """Fetch all daily orders/fills (`TTTC0081R`) following F/M vs D/E pagination safely."""
        return self._paginate(
            lambda **kw: build_daily_fills_request(
                self.account_no, self.account_prod, start_date=start_date, end_date=end_date, **kw
            ),
            "output1",
        )

    def fetch_all_balance(self) -> list[dict]:
        """Fetch all holdings (`TTTC8434R`) following F/M vs D/E pagination safely."""
        return self._paginate(
            lambda **kw: build_balance_request(self.account_no, self.account_prod, **kw),
            "output1",
        )

    def reconcile_account(self, start_date: str, end_date: str, *, at: str | None = None) -> dict:
        """Reconcile broker fills + balance, enforce non-regression, clear boot lock & uncertain intents."""
        fills_rows = self.fetch_all_daily_fills(start_date, end_date)
        balance_rows = self.fetch_all_balance()

        untracked_orders: list[str] = []
        matched_uncertain: list[str] = []

        for row in fills_rows:
            odno = str(row.get("odno") or row.get("ODNO") or "").strip()
            if not odno:
                raise ContractViolationError("daily fill row missing ODNO")
            symbol = str(row.get("pdno") or row.get("PDNO") or "").strip()
            qty = int(row.get("ord_qty", row.get("ORD_QTY", 0)))
            filled = int(row.get("tot_ccld_qty", row.get("TOT_CCLD_QTY", 0)))
            canceled = int(row.get("cncl_cfrm_qty", row.get("CNCL_CFRM_QTY", 0)))
            rmn_raw = row.get("rmn_qty", row.get("RMN_QTY"))
            if rmn_raw is not None and str(rmn_raw).strip() != "":
                rmn = _nonneg_int(int(rmn_raw), "rmn_qty")
                # Live KIS TTTC0081R may keep cncl_cfrm_qty="0" on canceled parents while setting rmn_qty="0".
                canceled = max(canceled, max(0, qty - filled - rmn))
            orgn_odno = str(row.get("orgn_odno") or row.get("ORGN_ODNO") or "").strip()
            dvsn_name = str(row.get("sll_buy_dvsn_cd_name") or "").strip()
            is_cancel_order = bool(
                orgn_odno and ("취소" in dvsn_name or str(row.get("cncl_yn") or "").strip().upper() == "Y")
            )
            if is_cancel_order:
                canceled = max(canceled, max(0, qty - filled))
            side_code = str(row.get("sll_buy_dvsn_cd") or row.get("SLL_BUY_DVSN_CD") or "")
            side = "sell" if side_code == "01" else ("buy" if side_code == "02" else str(row.get("side", "")))
            client_id = row.get("client_id")
            if client_id is None and odno in self.orders:
                client_id = self.orders[odno].get("client_id")

            # Enforce cumulative monotonicity against prior broker snapshot.
            prior = self.orders.get(odno)
            if prior is not None:
                if filled < prior["filled"] or canceled < prior["canceled"]:
                    raise ReconciliationRegressionError(
                        f"broker order {odno} regressed: {(prior['filled'], prior['canceled'])} -> {(filled, canceled)}"
                    )

            state = reconcile_exit(qty, qty, filled=filled, canceled=canceled)
            if client_id is None and odno not in self.orders and not is_cancel_order:
                untracked_orders.append(odno)

            order_entry = {
                "odno": odno,
                "orgno": str(row.get("ord_gno_brno") or row.get("ORD_GNO_BRNO") or ""),
                "client_id": client_id,
                "symbol": symbol,
                "side": side,
                "quantity": qty,
                "filled": state["filled"],
                "canceled": canceled,
                "active": state["active"],
            }
            if is_cancel_order:
                order_entry["is_cancel_order"] = True
                order_entry["orgn_odno"] = orgn_odno
            self.orders[odno] = order_entry
            if client_id in self.uncertain_intents:
                intent = self.uncertain_intents.pop(client_id)
                matched_uncertain.append(client_id)
                self.submit_receipts[client_id] = {
                    "status": "reconciled_accepted",
                    "client_id": client_id,
                    "odno": odno,
                    "filled": state["filled"],
                    "canceled": canceled,
                    "order_authorized": False,
                }
                if (
                    self.approval_db is not None
                    and self.approval_secret is not None
                    and client_id not in self._consumed_clients
                    and not (isinstance(intent.get("mandate_id"), str) and intent.get("mandate_id"))
                ):
                    ts = at or f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:8]}T12:00:00+09:00"
                    auth = approval_ledger.authorize_execution_intent(
                        self.approval_db,
                        self.approval_secret,
                        intent,
                        at=ts,
                        consume=True,
                    )
                    if auth["authorized"]:
                        self._consumed_clients.add(client_id)

        dropped_uncertain: list[str] = []
        for cid in list(self.uncertain_intents):
            self.uncertain_intents.pop(cid)
            dropped_uncertain.append(cid)
            self.submit_receipts[cid] = {
                "status": "reconciled_not_found_at_broker",
                "client_id": cid,
                "order_authorized": False,
            }

        positions: dict[str, int] = {}
        for item in balance_rows:
            sym = str(item.get("pdno") or item.get("PDNO") or "").strip()
            hqty = _nonneg_int(int(item.get("hldg_qty", item.get("HLDG_QTY", 0))), "hldg_qty")
            if sym:
                positions[sym] = hqty
        self.positions = positions
        self.boot_reconcile_required = False
        self._persist_state()

        return {
            "orders": {k: dict(v) for k, v in self.orders.items()},
            "positions": dict(self.positions),
            "resolved_uncertain": matched_uncertain,
            "absent_uncertain": dropped_uncertain,
            "untracked_orders": sorted(untracked_orders),
            "reconciled": not bool(self.uncertain_intents),
            "order_authorized": False,
        }
