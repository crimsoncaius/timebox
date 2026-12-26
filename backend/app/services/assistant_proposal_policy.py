"""Which tools a response may call next: bounded reads, then at most one proposal of each kind (ADR 0026).

A response may carry one Tracking Proposal and one task change proposal, each confirmed independently. Reads end once
any proposal is requested. Proposals may be requested together in one batch (one per kind, no reads) or in successive
calls; every attempt, valid or not, uses its kind's allowance, so recovery stays bounded.
"""

from __future__ import annotations

from app.services.assistant_limits import MAX_PROPOSALS, MAX_PROPOSALS_PER_KIND, MAX_READ_ROUNDS

PROPOSAL_KINDS = {
    "propose_tracking": "tracking",
    "propose_actual_block_change": "tracking",
    "propose_task_changes": "task",
    "propose_planning_change": "planning",
    "propose_habit_ticks": "domain",
    "propose_time_goal": "domain",
    "propose_setting": "domain",
    "record_workout": "domain",
}
DAY_ACTIONS = {
    "change_plan": "propose_planning_change",
    "change_tasks": "propose_task_changes",
    "record_activity": "propose_tracking",
    "change_recording": "propose_actual_block_change",
}
PROPOSAL_KINDS.update({name: PROPOSAL_KINDS[original] for name, original in DAY_ACTIONS.items()})
# Planning and Habit, Goal or Setting Proposals stand alone in their response; only a Tracking Proposal and a task
# change proposal may share one.
EXCLUSIVE_KINDS = {"planning", "domain"}


def is_proposal(name: str) -> bool:
    return name in PROPOSAL_KINDS


def paired(kinds):
    if len(kinds) != 2 or set(kinds) != {"task", "planning"}:
        return False
    from app.services.assistant_groups import supports_group
    return supports_group()


def _proposal_allowed(name: str, kinds: list[str]) -> bool:
    kind = PROPOSAL_KINDS[name]
    if not kinds or paired([*kinds, kind]):
        return True
    if kind in EXCLUSIVE_KINDS or any(k in EXCLUSIVE_KINDS for k in kinds):
        return False
    return kinds.count(kind) < MAX_PROPOSALS_PER_KIND


def available(tools: dict, state) -> dict:
    kinds = state.get("proposal_kinds") or []
    if state.get("proposals", 0) >= MAX_PROPOSALS:
        return {}
    proposed = bool(state.get("proposals", 0))
    return {name: value for name, value in tools.items()
            if (is_proposal(name) and _proposal_allowed(name, kinds))
            or (not is_proposal(name) and not proposed and state.get("read_rounds", 0) < MAX_READ_ROUNDS)}


def rejected(calls: list[dict], allowed: dict) -> bool:
    """A batch runs only when every call is available and it is all reads, or one proposal per kind."""
    if any(call["name"] not in allowed for call in calls):
        return True
    proposals = [PROPOSAL_KINDS[call["name"]] for call in calls if is_proposal(call["name"])]
    if not proposals:
        return False
    if len(proposals) > 1 and not paired(proposals) and any(kind in EXCLUSIVE_KINDS for kind in proposals):
        return True
    return len(proposals) != len(calls) or len(set(proposals)) != len(proposals)


def record(state, calls: list[dict]) -> dict:
    kinds = [PROPOSAL_KINDS[call["name"]] for call in calls]
    return {"proposals": state.get("proposals", 0) + len(calls),
            "proposal_kinds": [*(state.get("proposal_kinds") or []), *kinds]}
