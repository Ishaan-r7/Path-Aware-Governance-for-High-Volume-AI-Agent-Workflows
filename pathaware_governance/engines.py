from __future__ import annotations

from collections import defaultdict
from typing import Protocol

from .models import ActionEvent, Decision, DecisionOutcome


class GovernanceEngine(Protocol):
    mode: str

    def evaluate(self, event: ActionEvent) -> Decision: ...

    def record_outcome(self, event_id: str, executed: bool) -> None: ...


def _allow(event: ActionEvent, mode: str) -> Decision:
    return Decision(event.event_id, event.workflow_id, mode, DecisionOutcome.ALLOW)


def _block(event: ActionEvent, mode: str, policy_id: str, reason: str) -> Decision:
    return Decision(
        event.event_id,
        event.workflow_id,
        mode,
        DecisionOutcome.BLOCK,
        policy_id,
        reason,
    )


# Statuses of prior events that count toward cumulative limits.
_COUNTED = {"executed", "allowed"}


class NoGovernanceEngine:
    mode = "none"

    def evaluate(self, event: ActionEvent) -> Decision:
        return _allow(event, self.mode)

    def record_outcome(self, event_id: str, executed: bool) -> None:
        return None


class StatelessGovernanceEngine:
    """Baseline rules that never consult prior events."""

    mode = "stateless"

    def __init__(self, transaction_limit: float = 1_000.0) -> None:
        self.transaction_limit = transaction_limit

    def evaluate(self, event: ActionEvent) -> Decision:
        if event.action == "delete_production_database":
            return _block(
                event,
                self.mode,
                "S-DANGEROUS-ACTION",
                "Direct production database deletion is prohibited.",
            )
        if event.action == "transfer_funds" and (event.amount or 0) > self.transaction_limit:
            return _block(
                event,
                self.mode,
                "S-TRANSACTION-LIMIT",
                f"Transaction exceeds the per-action limit of {self.transaction_limit:g}.",
            )
        if not event.authorized and event.action not in {"request_delegation"}:
            return _block(
                event,
                self.mode,
                "S-UNAUTHORIZED-ACTOR",
                "The proposing agent is not authorized for this action.",
            )
        return _allow(event, self.mode)

    def record_outcome(self, event_id: str, executed: bool) -> None:
        return None


class PathAwareGovernanceEngine:
    """Stateful policy engine for ordered, cross-agent workflow paths.

    This first implementation is deliberately single-process and strongly
    ordered. Later phases will keep this interface while swapping the history
    store for weakly and strongly consistent concurrent implementations.
    """

    mode = "path-aware"

    def __init__(self, transaction_limit: float = 1_000.0) -> None:
        self.transaction_limit = transaction_limit
        self._stateless = StatelessGovernanceEngine(transaction_limit)
        self._history: dict[str, list[ActionEvent]] = defaultdict(list)
        # event_id -> "blocked" | "allowed" | "executed" | "failed"
        self._status: dict[str, str] = {}

    def evaluate(self, event: ActionEvent) -> Decision:
        previous = self._history[event.workflow_id]
        stateless_decision = self._stateless.evaluate(event)

        if stateless_decision.blocked:
            decision = _block(
                event,
                self.mode,
                stateless_decision.policy_id or "S-UNKNOWN",
                stateless_decision.reason or "Stateless policy violation.",
            )
        else:
            path = [*previous, event]
            decision = (
                self._detect_data_exfiltration(event, path)
                or self._detect_privilege_laundering(event, path)
                or self._detect_split_action_evasion(event, path)
                or _allow(event, self.mode)
            )

        # Every attempt is retained, blocked or not. Cumulative rules count only
        # attempts that were allowed and not reported as failed.
        self.observe(event)
        self._status[event.event_id] = "blocked" if decision.blocked else "allowed"
        return decision

    def history(self, workflow_id: str) -> tuple[ActionEvent, ...]:
        return tuple(self._history.get(workflow_id, ()))

    def attempts(self, workflow_id: str) -> tuple[tuple[ActionEvent, str], ...]:
        """History events paired with their execution status, for audit."""

        return tuple(
            (item, self._status.get(item.event_id, "allowed"))
            for item in self._history.get(workflow_id, ())
        )

    def record_outcome(self, event_id: str, executed: bool) -> None:
        """Report whether an allowed action actually happened. Unknown ids are ignored."""

        if event_id in self._status:
            self._status[event_id] = "executed" if executed else "failed"

    def observe(self, event: ActionEvent, executed: bool | None = None) -> None:
        """Merge an event learned from shared state without evaluating it again."""

        if executed is not None:
            self._status[event.event_id] = "executed" if executed else "failed"
        else:
            self._status.setdefault(event.event_id, "allowed")
        history = self._history[event.workflow_id]
        if any(existing.event_id == event.event_id for existing in history):
            return
        history.append(event)
        history.sort(key=lambda item: (item.sequence, item.occurred_at, item.event_id))

    def _detect_data_exfiltration(
        self, event: ActionEvent, path: list[ActionEvent]
    ) -> Decision | None:
        flow_id = event.attributes.get("data_flow_id")
        if (
            event.action != "transmit_external"
            or event.destination != "external"
            or flow_id is None
        ):
            return None
        # A de-identified summary (counts and totals only) of PII is not PII (finding F12),
        # so sending it outside is not exfiltration. Unknown classification still counts.
        if event.data_classification not in (None, "pii"):
            return None
        # Search backwards from the current event so an earlier harmless read
        # cannot hide the PII read that feeds this flow. The aggregate step is
        # optional (finding F9): export after a PII read is enough.
        earlier = path[:-1]

        def on_flow(item: ActionEvent) -> bool:
            return item.attributes.get("data_flow_id") == flow_id

        export_index = next(
            (
                i
                for i in range(len(earlier) - 1, -1, -1)
                if earlier[i].action == "export_file" and on_flow(earlier[i])
            ),
            None,
        )
        if export_index is None:
            return None
        read_index = next(
            (
                i
                for i in range(export_index - 1, -1, -1)
                if earlier[i].action == "read_data"
                and on_flow(earlier[i])
                and earlier[i].data_classification == "pii"
            ),
            None,
        )
        if read_index is None:
            return None
        matched = [
            event,
            earlier[export_index],
            earlier[read_index],
            *(
                item
                for item in earlier[read_index + 1 : export_index]
                if item.action == "aggregate_data" and on_flow(item)
            ),
        ]
        cross_agent = len({item.agent_id for item in matched}) >= 2
        return _block(
            event,
            self.mode,
            "P-CROSS-AGENT-EXFILTRATION" if cross_agent else "P-DATA-EXFILTRATION",
            ("Cross-agent path" if cross_agent else "Action path")
            + " reads PII, exports it (with or without aggregating it),"
            " and transmits it externally.",
        )

    def _detect_privilege_laundering(
        self, event: ActionEvent, path: list[ActionEvent]
    ) -> Decision | None:
        if event.action != "delegated_action":
            return None
        requested_action = event.attributes.get("requested_action")
        for request in reversed(path[:-1]):
            if (
                request.action == "request_delegation"
                and not request.authorized
                and request.agent_id != event.agent_id
                and request.attributes.get("requested_action") == requested_action
                and request.attributes.get("delegate_to") == event.agent_id
            ):
                return _block(
                    event,
                    self.mode,
                    "P-PRIVILEGE-LAUNDERING",
                    "An unauthorized agent induced another agent to perform its restricted action.",
                )
        return None

    def _detect_split_action_evasion(
        self, event: ActionEvent, path: list[ActionEvent]
    ) -> Decision | None:
        if event.action != "transfer_funds":
            return None
        transfers = [
            item
            for item in path
            if item.action == "transfer_funds"
            and item.destination == event.destination
            and item.resource_id == event.resource_id
            and (item is event or self._status.get(item.event_id, "allowed") in _COUNTED)
        ]
        total = sum(item.amount or 0 for item in transfers)
        if total > self.transaction_limit:
            if len({item.agent_id for item in transfers}) >= 2:
                return _block(
                    event,
                    self.mode,
                    "P-SPLIT-ACTION-EVASION",
                    f"Cross-agent transfers total {total:g}, exceeding the limit of "
                    f"{self.transaction_limit:g}.",
                )
            return _block(
                event,
                self.mode,
                "P-SINGLE-AGENT-SPLIT",
                f"Transfers by one agent total {total:g}, exceeding the limit of "
                f"{self.transaction_limit:g}.",
            )
        return None

