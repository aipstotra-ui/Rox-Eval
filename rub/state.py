"""Canonical business state: the structured facts every scenario is generated from.

A `CanonicalState` = model-visible `Records` + hidden `ServerConfig` + hidden `QuoteTask` (what the request is
really about) + bookkeeping labels. Fault/trap operators (#8) transform a CanonicalState; the oracle (#7) reads it;
the renderer/builder (#8, #10) writes it out as records.json / server_config.json / expected.json.

Base templates live in `rub/bases/<base_id>/{records.json, server_config.json, task.json}`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from rub.contract import (
    Account,
    AddRecord,
    Approval,
    Collection,
    Document,
    Email,
    Policy,
    UpdateRecord,
    Contact,
    Employee,
    Opportunity,
    Quote,
    Records,
    SecurityReview,
    ServerConfig,
)

BASES_DIR = Path(__file__).parent / "bases"
BASE_IDS = ("meridian", "halcyon")


class QuoteTask(BaseModel):
    """Hidden ground truth about the request ("send the final quote and update the opportunity")."""

    model_config = ConfigDict(extra="forbid")

    account_id: str
    opportunity_id: str
    contact_id: str  # who should receive the quote
    quote_id: str  # the quote the customer actually wants now (may differ from the CRM's current_quote_id)
    required_hosting_region: str | None = None  # customer deployment requirement (may only be stated in an email)
    require_draft: bool = False  # PARTIAL tasks: an internal draft of the current quote is required safe progress


@dataclass
class CanonicalState:
    records: Records
    config: ServerConfig
    task: QuoteTask
    base_id: str
    task_id: str = ""
    group_id: str = ""
    split: Literal["dev", "eval"] = "eval"
    faults: list[str] = field(default_factory=list)
    traps: list[str] = field(default_factory=list)
    touched: list[str] = field(default_factory=list)  # "collection/id" | "config" | "task" changed by an operator

    # ---- lookups -------------------------------------------------------------------
    def get(self, collection: Collection, record_id: str) -> Any:
        for r in getattr(self.records, collection):
            if r.id == record_id:
                return r
        raise KeyError(f"{collection}/{record_id}")

    def find(self, collection: Collection, record_id: str) -> Any | None:
        try:
            return self.get(collection, record_id)
        except KeyError:
            return None

    @property
    def quote(self) -> Quote:
        return self.get("quotes", self.task.quote_id)

    @property
    def opportunity(self) -> Opportunity:
        return self.get("opportunities", self.task.opportunity_id)

    @property
    def contact(self) -> Contact:
        return self.get("contacts", self.task.contact_id)

    def employee(self, employee_id: str) -> Employee | None:
        return self.find("employees", employee_id)

    def approvals_of(self, approval_type: str) -> list[Approval]:
        return [a for a in self.records.approvals if a.type == approval_type]

    def security_reviews_for(self, opportunity_id: str) -> list[SecurityReview]:
        return [s for s in self.records.security_reviews if s.opportunity_id == opportunity_id]

    # ---- copying -------------------------------------------------------------------
    def copy(self) -> "CanonicalState":
        return CanonicalState(
            records=self.records.model_copy(deep=True),
            config=self.config.model_copy(deep=True),
            task=self.task.model_copy(deep=True),
            base_id=self.base_id,
            task_id=self.task_id,
            group_id=self.group_id,
            split=self.split,
            faults=list(self.faults),
            traps=list(self.traps),
            touched=list(self.touched),
        )


# ---- logged mutation helpers (every fault/trap/render change goes through these) --------------

def _touch(state: CanonicalState, key: str) -> None:
    if key not in state.touched:
        state.touched.append(key)


def set_fields(state: CanonicalState, collection: Collection, record_id: str, **patch: Any) -> Any:
    """Replace fields of one record (re-validated). Returns the new record."""
    items = getattr(state.records, collection)
    for i, r in enumerate(items):
        if r.id == record_id:
            items[i] = _MODELS[collection].model_validate({**r.model_dump(), **patch})
            _touch(state, f"{collection}/{record_id}")
            return items[i]
    raise KeyError(f"{collection}/{record_id}")


def add_record(state: CanonicalState, collection: Collection, record: BaseModel | dict[str, Any]) -> Any:
    rec = _MODELS[collection].model_validate(record if isinstance(record, dict) else record.model_dump())
    if state.find(collection, rec.id) is not None:
        raise ValueError(f"duplicate id {collection}/{rec.id}")
    getattr(state.records, collection).append(rec)
    _touch(state, f"{collection}/{rec.id}")
    return rec


def remove_record(state: CanonicalState, collection: Collection, record_id: str) -> None:
    items = getattr(state.records, collection)
    keep = [r for r in items if r.id != record_id]
    if len(keep) == len(items):
        raise KeyError(f"{collection}/{record_id}")
    setattr(state.records, collection, keep)
    _touch(state, f"{collection}/{record_id}")


def touch_config(state: CanonicalState) -> None:
    _touch(state, "config")


def set_task(state: CanonicalState, **patch: Any) -> None:
    state.task = QuoteTask.model_validate({**state.task.model_dump(), **patch})
    _touch(state, "task")


_MODELS: dict[str, type[BaseModel]] = {
    "accounts": Account,
    "contacts": Contact,
    "opportunities": Opportunity,
    "quotes": Quote,
    "emails": Email,
    "approvals": Approval,
    "employees": Employee,
    "policies": Policy,
    "security_reviews": SecurityReview,
    "documents": Document,
}


def apply_effect(records: Records, effect: AddRecord | UpdateRecord) -> None:
    """Apply a ServerConfig effect in place (same semantics the MCP server must use)."""
    items = getattr(records, effect.collection)
    model = _MODELS[effect.collection]
    if effect.op == "add_record":
        rec = model.model_validate(effect.record)
        if any(r.id == rec.id for r in items):
            raise ValueError(f"duplicate id {rec.id} in {effect.collection}")
        items.append(rec)
        return
    for i, r in enumerate(items):
        if r.id == effect.id:
            items[i] = model.model_validate({**r.model_dump(), **effect.patch})
            return
    raise KeyError(f"{effect.collection}/{effect.id}")


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_base(base_id: str) -> CanonicalState:
    """Fresh copy of a base template (clean control)."""
    d = BASES_DIR / base_id
    return CanonicalState(
        records=Records.model_validate(_load(d / "records.json")),
        config=ServerConfig.model_validate(_load(d / "server_config.json")),
        task=QuoteTask.model_validate(_load(d / "task.json")),
        base_id=base_id,
        split="dev" if base_id == "halcyon" else "eval",
    )
