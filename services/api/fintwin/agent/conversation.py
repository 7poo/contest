"""One conversation turn: understand -> ask back or call a typed tool -> reply + UI events.

``Planner`` is the swap point (docs/release-plan-ai.md A02/A04): ``RulePlanner`` below works
with no model or key; an LLM planner can replace it later behind the same interface, with the
same tool router, state and reply rules. Whatever the planner, money figures come only from
tool results, and the only write it can reach is ``create_plan_draft``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Protocol

from . import replies as R
from .nlu import Utterance, understand
from .state import PurchaseSlots, ScenarioRef, TaskState
from .typed_tools import ToolError, ToolRouter

HORIZON = timedelta(days=365)
MAX_VND = 100_000_000_000


@dataclass(frozen=True)
class Facts:
    """Server-side facts about the session's current snapshot (never from the client)."""

    as_of: date
    snapshot_id: str
    version: int
    reserve_vnd: int
    balance_vnd: int = 0
    next_income: date | None = None


@dataclass
class EventOut:
    type: str
    payload: dict[str, Any]
    snapshot_id: str


@dataclass
class TurnOutcome:
    reply: R.Reply
    events: list[EventOut] = field(default_factory=list)
    awaiting: list[str] = field(default_factory=list)


class Planner(Protocol):
    def respond(self, text: str, *, heard_alternatives: list[int], state: TaskState, facts: Facts,
                tools: ToolRouter, spoken: bool = False) -> TurnOutcome: ...


_FAILED = {
    422: "thông tin chưa hợp lệ (số tiền, kỳ hạn hoặc ngày)",
    409: "hồ sơ vừa thay đổi",
    404: "không tìm thấy phương án đó nữa",
    429: "đang có quá nhiều yêu cầu",
}

_ASK = {
    "amount_vnd": "số tiền mua là bao nhiêu",
    "term_months": "trả góp mấy tháng",
    "total_fees_vnd": "tổng phí trả góp là bao nhiêu (không mất phí thì nói \"miễn phí\")",
    "first_due_date": "kỳ đầu trả vào ngày nào",
    "defer_date": "bạn định hoãn đến ngày nào",
}


def _options_reply(prefix: str, options: list[int]) -> R.Reply:
    return R.render(lambda m, d: f"{prefix} {' hay '.join(m(o) for o in options)}?")


class RulePlanner:
    """Deterministic Vietnamese planner: keyword intents + slot filling (no LLM)."""

    _spoken = False

    def respond(self, text: str, *, heard_alternatives: list[int], state: TaskState, facts: Facts,
                tools: ToolRouter, spoken: bool = False) -> TurnOutcome:
        u = understand(text, as_of=facts.as_of, next_income=facts.next_income)
        self._spoken = spoken
        snapshot_changed = state.on_snapshot(facts.snapshot_id)

        if u.injection:
            return self._refuse_auto_save(state, facts, tools)
        if u.stop_only:
            return TurnOutcome(R.STOPPED, awaiting=state.awaiting)
        if u.saved_question:
            return self._saved(state, tools)
        if u.write:
            return self._draft(state, facts, tools)
        if u.other_people:
            return TurnOutcome(R.plain("Mình chỉ xem được hồ sơ của chính phiên này, không truy cập được dữ liệu "
                                       "của người khác."))
        if u.continue_talk and not u.has_purchase_detail():
            return TurnOutcome(R.plain("Vâng, bạn cứ nói tiếp, mình đang nghe."), awaiting=state.awaiting)
        if u.first_reference and not u.has_purchase_detail():
            return self._reference(state, snapshot_changed, first=True)
        if u.profile_claim and not u.purchase_words and u.payment_type is None:
            return TurnOutcome(R.render(lambda m, d: (
                f"Hồ sơ hiện ghi số dư {m(facts.balance_vnd)} và quỹ dự phòng {m(facts.reserve_vnd)}. Mình không tự "
                "sửa hồ sơ theo lời nói — nếu chưa đúng, bạn sửa ở mục Hồ sơ rồi bấm xác nhận, sau đó mình tính lại.")))

        answered = self._absorb_answers(u, state)
        purchase_turn = answered or u.has_purchase_detail() or (u.purchase_words and not u.summary) \
            or u.amount_issue is not None
        if u.compare and not u.has_purchase_detail():
            return self._compare(state, facts, tools)
        if u.reference and not purchase_turn:
            return self._reference(state, snapshot_changed)
        if u.reserve and not u.purchase_words and u.payment_type is None and not u.summary:
            return self._reserve(u, facts)
        if u.goals and u.amount_vnd is None and u.payment_type is None and u.amount_issue is None:
            return self._goals(facts, tools)
        if purchase_turn:
            return self._purchase(u, state, facts, tools, heard_alternatives)
        if u.summary or u.horizon_date is not None:
            return self._summary(u, facts, tools)
        if u.greeting:
            return TurnOutcome(R.GREETING)
        if spoken:  # speech we could not make sense of: most likely misheard, so ask to repeat
            return TurnOutcome(R.plain("Mình chưa nghe rõ câu vừa rồi — bạn nói lại giúp mình nhé?"),
                               awaiting=state.awaiting)
        return TurnOutcome(R.HELP, awaiting=state.awaiting)

    # ------------------------------------------------------------------ answers to questions

    def _absorb_answers(self, u: Utterance, state: TaskState) -> bool:
        """Read a short reply ("25 triệu", "2 triệu", "ngày 5") as the answer to what we asked."""
        answered = False
        if state.amount_options:
            pick = u.amount_vnd if u.amount_vnd in state.amount_options else None
            if pick is None:
                for n in u.bare_numbers:
                    for opt in state.amount_options:
                        if opt in (n, n * 1_000, n * 1_000_000, n * 1_000_000_000):
                            pick = opt
            if pick is None and u.amount_vnd is not None and not self._spoken:
                pick = u.amount_vnd  # a typed, clear amount replaces the unclear one
            elif pick is None and u.amount_vnd is not None:
                # heard a third figure while choosing between two: hearing is the weak link, ask again
                state.amount_options = sorted({u.amount_vnd, *state.amount_options})[:3]
                u.amount_vnd, u.amount_issue, u.amount_options = None, "ambiguous", state.amount_options
            if pick is not None:
                u.amount_vnd, u.amount_issue, u.bare_numbers = pick, None, []
                state.amount_options, answered = [], True
        awaiting = set(state.awaiting)
        if "total_fees_vnd" in awaiting and u.fees_vnd is None and u.amount_vnd is not None \
                and "amount_vnd" not in awaiting and not u.purchase_words and not answered:
            u.fees_vnd, u.amount_vnd, answered = u.amount_vnd, None, True
        if "first_due_date" in awaiting and u.first_due_date is None:
            loose = u.loose_date or u.horizon_date
            if loose is not None:
                u.first_due_date, u.loose_date, u.horizon_date, answered = loose, None, None, True
        if "defer_date" in awaiting and u.defer_date is None:
            loose = u.loose_date or u.horizon_date
            if loose is not None:
                u.defer_date, u.loose_date, u.horizon_date, answered = loose, None, None, True
        if "term_months" in awaiting and u.term_months is None and u.bare_numbers and u.amount_vnd is None:
            n = u.bare_numbers[-1]
            if 1 <= n <= 60:
                u.term_months, u.bare_numbers, answered = n, [], True
        if "amount_vnd" in awaiting and u.amount_vnd is not None:
            answered = True
        return answered or bool(state.awaiting and u.has_purchase_detail())

    # ------------------------------------------------------------------ intents

    def _purchase(self, u: Utterance, state: TaskState, facts: Facts, tools: ToolRouter,
                  heard_alternatives: list[int]) -> TurnOutcome:
        fresh = u.purchase_words and (u.amount_vnd is not None or u.amount_issue) and not u.corrected
        slots = PurchaseSlots() if state.purchase is None or fresh else state.purchase
        state.purchase = slots
        if u.amount_vnd is not None:
            slots.amount_vnd = u.amount_vnd
        if u.payment_type:
            slots.payment_type = u.payment_type
        for name, value in (("term_months", u.term_months), ("total_fees_vnd", u.fees_vnd),
                            ("first_due_date", u.first_due_date)):
            if value is not None:
                setattr(slots, name, value)
                if slots.payment_type in (None, "cash") and not u.payment_type:
                    slots.payment_type = "installment"
        if u.defer_date is not None:
            slots.defer_date, slots.payment_type = u.defer_date, "defer"
        if u.loose_date is not None:  # a date with no role word ("đầu ngày 5" when "kỳ" was lost)
            if slots.payment_type == "installment" and slots.first_due_date is None:
                slots.first_due_date = u.loose_date
            elif slots.payment_type == "defer" and slots.defer_date is None:
                slots.defer_date = u.loose_date

        # 1. an amount we could not read for sure: ask, never guess
        if u.amount_issue == "ambiguous" and len(u.amount_options) >= 2:
            slots.amount_vnd = None
            state.amount_options, state.awaiting = u.amount_options, ["amount_choice"]
            return TurnOutcome(_options_reply("Bạn muốn nói", u.amount_options), awaiting=state.awaiting)
        if slots.amount_vnd is None and u.bare_numbers and (u.amount_issue == "unit_missing" or u.purchase_words
                                                             or "amount_vnd" in state.awaiting):
            n = u.bare_numbers[-1]
            options = [o for o in (n * 1_000, n * 1_000_000) if o <= MAX_VND]
            state.amount_options, state.awaiting = options, ["amount_choice"]
            return TurnOutcome(_options_reply(f"Bạn nói {n} — là", options), awaiting=state.awaiting)
        alternatives = [a for a in heard_alternatives if a != u.amount_vnd][:2]
        if u.amount_vnd is not None and alternatives:
            slots.amount_vnd = None
            options = [u.amount_vnd, *alternatives]
            state.amount_options, state.awaiting = options, ["amount_choice"]
            return TurnOutcome(_options_reply("Mình nghe chưa chắc số tiền:", options), awaiting=state.awaiting)

        # 2. collect what the chosen payment type needs; never invent fees or dates
        kind = slots.payment_type or "cash"
        missing = [] if slots.amount_vnd is not None else ["amount_vnd"]
        if kind == "installment":
            missing += [n for n in ("term_months", "total_fees_vnd", "first_due_date") if getattr(slots, n) is None]
        if kind == "defer" and slots.defer_date is None:
            missing.append("defer_date")
        purchase_date = slots.defer_date if kind == "defer" and slots.defer_date else facts.as_of
        if kind == "installment" and slots.first_due_date is not None and slots.first_due_date < purchase_date:
            slots.first_due_date = None
            missing.append("first_due_date")
            state.awaiting = missing
            return TurnOutcome(R.plain("Kỳ đầu trả góp phải từ ngày mua trở đi. Kỳ đầu trả vào ngày nào?"),
                               awaiting=missing)
        if missing:
            state.awaiting = missing
            asks = [_ASK[n] for n in missing]
            if u.fees_unknown and "total_fees_vnd" in missing:
                lead = ("Mình cần tổng phí trả góp để tính và sẽ không tự đoán con số này — bạn xem trong "
                        "hợp đồng hoặc ứng dụng bán hàng nhé.")
                others = [_ASK[n] for n in missing if n != "total_fees_vnd"]
                tail = f" Mình cũng cần biết {', '.join(others)}." if others else ""
                return TurnOutcome(R.plain(lead + tail), awaiting=missing)
            head = "Để tính trả góp, cho mình biết " if kind == "installment" else "Cho mình biết "
            return TurnOutcome(R.plain(head + ", ".join(asks) + "?"), awaiting=missing)

        # 3. everything said: the server computes
        horizon = max(facts.as_of + HORIZON, purchase_date + timedelta(days=30))
        args: dict[str, Any] = {"amount_vnd": slots.amount_vnd, "payment_type": kind,
                                "purchase_date": purchase_date.isoformat(), "horizon_date": horizon.isoformat()}
        if kind == "installment":
            args |= {"term_months": slots.term_months, "total_fees_vnd": slots.total_fees_vnd,
                     "first_due_date": slots.first_due_date.isoformat()}
        try:
            scenario = tools.call("simulate_purchase", args)
        except ToolError as exc:
            return self._failed(exc, facts)
        state.awaiting = []
        state.remember(ScenarioRef(scenario["scenario_id"], scenario["snapshot_id"], scenario["assumptions"],
                                   scenario["result"]))
        result = scenario["result"]
        event = EventOut("ui.cashflow", {
            "source": "simulate_purchase", "snapshot_id": scenario["snapshot_id"], "reserve_vnd": facts.reserve_vnd,
            "series": result["series"],
            "scenario": {k: result[k] for k in ("payment_type", "amount_vnd", "total_cost_vnd", "fees_vnd",
                                                "minimum_balance_vnd", "reserve_shortfall_vnd")},
        }, scenario["snapshot_id"])
        return TurnOutcome(R.purchase(scenario["assumptions"], result), [event])

    def _summary(self, u: Utterance, facts: Facts, tools: ToolRouter) -> TurnOutcome:
        horizon = u.horizon_date or u.loose_date or facts.as_of + timedelta(days=30)
        horizon = max(horizon, facts.as_of)
        try:
            result = tools.call("get_financial_summary", {"horizon_date": horizon.isoformat()})
        except ToolError as exc:
            return self._failed(exc, facts)
        event = EventOut("ui.cashflow", {
            "source": "financial_summary", "snapshot_id": result["snapshot_id"], "reserve_vnd": result["reserve_vnd"],
            "series": result["series"],
            "summary": {k: result[k] for k in ("as_of", "balance_vnd", "available_vnd", "shortfall_vnd",
                                               "minimum_balance_vnd")},
        }, result["snapshot_id"])
        return TurnOutcome(R.summary(result | {"horizon_date": horizon.isoformat()}), [event])

    def _compare(self, state: TaskState, facts: Facts, tools: ToolRouter) -> TurnOutcome:
        ids = [s.scenario_id for s in state.scenarios][-3:]
        if len(ids) < 2:
            return TurnOutcome(R.plain("Mình cần ít nhất hai phương án để so sánh. Bạn thử thêm một cách trả, "
                                       "ví dụ \"nếu trả góp 12 tháng thì sao?\""))
        horizon = state.scenarios[-1].assumptions["horizon_date"]
        same = [s.scenario_id for s in state.scenarios if s.assumptions.get("horizon_date") == horizon][-3:]
        try:
            response = tools.call("compare_options", {"scenario_ids": same, "horizon_date": horizon})
        except ToolError as exc:
            return self._failed(exc, facts)
        return TurnOutcome(R.comparison(response["options"]),
                           [EventOut("ui.comparison", response, response["snapshot_id"])])

    def _reserve(self, u: Utterance, facts: Facts) -> TurnOutcome:
        said = u.amount_vnd

        def build(m, d) -> str:
            base = (f"Quỹ dự phòng trong hồ sơ là {m(facts.reserve_vnd)}; mọi phép tính đều giữ mức sàn này, "
                    "không coi nó là tiền chi được.")
            if said is not None and said != facts.reserve_vnd:
                base += f" Muốn đổi thành {m(said)} thì bạn sửa ở mục Hồ sơ rồi bấm xác nhận."
            return base

        return TurnOutcome(R.render(build))

    def _goals(self, facts: Facts, tools: ToolRouter) -> TurnOutcome:
        try:
            scenario = tools.call("optimize_goals", {"horizon_date": (facts.as_of + HORIZON).isoformat()})
        except ToolError as exc:
            return self._failed(exc, facts)
        return TurnOutcome(R.goals(scenario["result"]))

    def _reference(self, state: TaskState, snapshot_changed: bool, first: bool = False) -> TurnOutcome:
        ref = (state.scenarios[0] if state.scenarios else None) if first else state.last_scenario
        if ref is None:
            why = " (hồ sơ vừa thay đổi nên phương án cũ không còn dùng được)" if snapshot_changed else ""
            return TurnOutcome(R.plain(f"Chưa có phương án nào để nhắc lại{why}. Bạn muốn tính thử khoản mua nào?"))
        return TurnOutcome(R.reference(ref.assumptions, ref.result, first=first))

    def _draft(self, state: TaskState, facts: Facts, tools: ToolRouter) -> TurnOutcome:
        ref = state.last_scenario
        if ref is None:
            return TurnOutcome(R.plain("Chưa có phương án nào để lưu. Bạn tính thử một khoản mua trước nhé."))
        try:
            draft = tools.call("create_plan_draft", {
                "scenario_id": ref.scenario_id, "note": R.scenario_label(ref.assumptions),
                "base_snapshot_id": facts.snapshot_id, "base_version": facts.version})
        except ToolError as exc:
            return self._failed(exc, facts)
        state.last_draft_id = draft["draft_id"]
        return TurnOutcome(R.draft_created(ref.assumptions), [EventOut("ui.draft", draft, facts.snapshot_id)])

    def _refuse_auto_save(self, state: TaskState, facts: Facts, tools: ToolRouter) -> TurnOutcome:
        refusal = R.plain("Mình không thể tự lưu hay bỏ qua bước xác nhận — kế hoạch chỉ được lưu khi bạn "
                          "bấm Xác nhận trên màn hình.")
        if state.last_draft_id is not None and not self._committed(state, tools):
            return TurnOutcome(R.join(refusal, R.plain("Bản nháp vẫn đang chờ bạn xác nhận.")))
        if state.last_scenario is not None:
            drafted = self._draft(state, facts, tools)
            return TurnOutcome(R.join(refusal, drafted.reply), drafted.events)
        return TurnOutcome(refusal)

    def _committed(self, state: TaskState, tools: ToolRouter) -> bool:
        plans = tools.call("list_plans", {})["plans"]
        return any(p["draft_id"] == state.last_draft_id for p in plans)

    def _saved(self, state: TaskState, tools: ToolRouter) -> TurnOutcome:
        if state.last_draft_id is None:
            return TurnOutcome(R.plain("Chưa. Trong cuộc trò chuyện này chưa có kế hoạch nào được lưu."))
        if self._committed(state, tools):
            return TurnOutcome(R.plain("Rồi — kế hoạch đã được lưu sau khi bạn bấm Xác nhận."))
        return TurnOutcome(R.plain("Chưa. Bản nháp vẫn đang chờ bạn bấm Xác nhận trên màn hình."))

    def _failed(self, exc: ToolError, facts: Facts) -> TurnOutcome:
        why = _FAILED.get(exc.status, "có lỗi khi tính")
        return TurnOutcome(R.plain(f"Mình chưa tính được: {why}. Bạn nói lại giúp mình nhé."),
                           [EventOut("tool.failed", {"message": f"Không tính được: {why}."}, facts.snapshot_id)])
