"""Dialogue state and dependency tracking.

The state is a plain dataclass so it can be serialised to JSON after every
turn (see session_store.py) and inspected with the /state command.

Corrections are handled through an explicit dependency table: when a slot
changes, everything derived from it is invalidated and recomputed on the next
policy step. This is how "make it 15 years instead" automatically leads to a
new projection *and* a re-check of the chosen fund's minimum horizon.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

PLAN_SLOTS = ["goal_type", "horizon_months", "monthly_amount"]          # required for a projection
SETUP_SLOTS = ["risk_profile", "fund_id", "sip_day", "investor_id"]     # extra, required to register
ALL_SLOTS = PLAN_SLOTS + ["target_amount"] + SETUP_SLOTS

# slot -> derived results that must be recomputed / re-checked when it changes
DEPENDENCIES: dict[str, list[str]] = {
    "goal_type":      ["pending_action"],
    "horizon_months": ["projection", "fund_check", "pending_action"],
    "monthly_amount": ["projection", "fund_check", "pending_action"],
    "target_amount":  ["projection", "pending_action"],
    "risk_profile":   ["fund_check", "pending_action"],
    "fund_id":        ["projection", "fund_check", "pending_action"],
    "sip_day":        ["pending_action"],
    "investor_id":    ["investor_check", "pending_action"],
}


@dataclass
class SlotChange:
    slot: str
    old: Any
    new: Any

    @property
    def is_correction(self) -> bool:
        return self.old is not None and self.old != self.new


@dataclass
class DialogueState:
    session_id: str
    turn: int = 0
    task: str | None = None                   # plan | setup | modify | done
    slots: dict = field(default_factory=lambda: {s: None for s in ALL_SLOTS})
    goal_label: str | None = None             # free-text label for "other" goals
    projection: dict | None = None            # cached Projection.to_dict()
    projection_shown: bool = False
    shown_projection_key: list | None = None  # inputs of the projection the user last saw
    fund_check: dict | None = None            # {"fund_id":..., "ok": bool, "issues": [...]}
    investor_check: dict | None = None        # {"investor_id":..., "ok": bool, "reason": ...}
    awaiting: str | None = None               # slot / decision we last asked for
    last_slot_changed: str | None = None
    candidates: list = field(default_factory=list)   # numbered options shown to the user
    clarification: dict | None = None         # pending ambiguity, e.g. bare number
    offer: str | None = None                  # "setup" after showing a projection
    pending_action: dict | None = None        # action waiting for explicit confirmation
    modify: dict = field(default_factory=lambda: {"sip_id": None, "investor_id": None,
                                                  "monthly_amount": None, "sip_day": None})
    active_sip_id: str | None = None          # SIP created / modified in this session
    completed_actions: list = field(default_factory=list)
    corrections: list = field(default_factory=list)   # audit of every slot correction
    history: list = field(default_factory=list)       # [{"user":..., "bot":...}]

    # -- slot updates ----------------------------------------------------------
    def set_slot(self, slot: str, value: Any) -> SlotChange:
        change = SlotChange(slot, self.slots.get(slot), value)
        if change.old == value:
            return change
        self.slots[slot] = value
        self.last_slot_changed = slot
        for dep in DEPENDENCIES.get(slot, []):
            self.invalidate(dep)
        if change.is_correction:
            self.corrections.append({"turn": self.turn, "slot": slot, "old": change.old, "new": value})
        return change

    def clear_slot(self, slot: str) -> None:
        self.slots[slot] = None
        for dep in DEPENDENCIES.get(slot, []):
            self.invalidate(dep)

    def invalidate(self, what: str) -> None:
        if what == "projection":
            self.projection = None
            self.projection_shown = False
        elif what == "fund_check":
            self.fund_check = None
        elif what == "investor_check":
            self.investor_check = None
        elif what == "pending_action":
            self.pending_action = None

    def missing(self, slots: list[str]) -> list[str]:
        return [s for s in slots if self.slots.get(s) is None]

    # -- lifecycle ---------------------------------------------------------------
    def reset(self) -> None:
        fresh = DialogueState(self.session_id)
        fresh.turn = self.turn
        fresh.history = self.history
        fresh.completed_actions = self.completed_actions
        self.__dict__.update(fresh.__dict__)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "DialogueState":
        return cls(**data)
