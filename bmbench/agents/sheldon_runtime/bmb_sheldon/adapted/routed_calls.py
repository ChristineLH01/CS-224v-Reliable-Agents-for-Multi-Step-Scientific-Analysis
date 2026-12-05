"""`routed_calls`: the calls where the model's knowledge decides go to a stronger model.

On gpt-6-luna, the answers SHELDON misses are knowledge it lacks, not a search it does
badly. Luna's own survey shows it the diphenhydramine ion, yet it never names the drug;
sol names it in round 1's explore from the ion's exact mass. Once an answer is among
the hypotheses, luna's tests confirm it. So round 1's explore, where the first hypotheses
are written, goes to the strong model, and so does finalize, where luna may follow a
record's framing to the other reading of an ambiguous question (recsvh). Every test,
later explore, comparison, revision and stop check stays on the run's model.

This change wraps the run's LLM. A call tagged `session.explore` (`explore` in staged
mode, or a dotted child of either) goes to `routed_model` while one of
`routed_explore_rounds` is open, and so does a call tagged `finalize` unless
`routed_finalize` is false. Every other call, and every prompt, is unchanged. A call that already names a model
keeps it.

The open round is read off the trace: one more than the rounds `round.done` has closed.
So the run loop needs no hook of its own. In session mode, round 1's conversation starts
on the routed model (explore) and goes on on the run's model (select, comparative
analysis, exploit). The transport then replays the routed replies without their
encrypted reasoning, which only the model that wrote it can read.

Params (SHELDON's `params`):
  routed_model            where routed calls go (default gpt-6.1-sol). bmbench prices it
                          from agent.usd_per_mtok_by_model.
  routed_explore_rounds   the rounds whose explore is routed (default [1])
  routed_finalize         route finalize too (default true)
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from typing import Any

NAME = "routed_calls"
#: the trace event each routed call writes
EVENT = "routed_calls.route"
#: the same default as bmbench.config.ROUTED_MODEL (a test keeps the two equal)
DEFAULT_MODEL = "gpt-6.1-sol"
DEFAULT_EXPLORE_ROUNDS = (1,)
DEFAULT_FINALIZE = True
EXPLORE_TAGS = ("session.explore", "explore")
FINALIZE_TAG = "finalize"


def matches(tag: str, stems: tuple[str, ...]) -> bool:
    """`tag` is one of `stems`, or a dotted child of one (`session.explore.x`)."""
    return any(tag == s or tag.startswith(s + ".") for s in stems)


class Router:
    """Which calls go to the routed model, and a count of those that did."""

    def __init__(self, trace: Any, model: str = DEFAULT_MODEL,
                 explore_rounds: tuple[int, ...] = DEFAULT_EXPLORE_ROUNDS, finalize: bool = DEFAULT_FINALIZE) -> None:
        self.trace = trace
        self.model = model
        self.explore_rounds = tuple(int(r) for r in explore_rounds)
        self.finalize = finalize
        self.routed: Counter[str] = Counter()

    @classmethod
    def from_params(cls, trace: Any, param: Any) -> Router:
        rounds = param("routed_explore_rounds", list(DEFAULT_EXPLORE_ROUNDS))
        if isinstance(rounds, (int, str)):
            rounds = [rounds]
        return cls(trace, model=str(param("routed_model", DEFAULT_MODEL)).strip() or DEFAULT_MODEL,
                   explore_rounds=tuple(int(r) for r in rounds),
                   finalize=bool(param("routed_finalize", DEFAULT_FINALIZE)))

    def open_round(self) -> int:
        of_kind = getattr(self.trace, "of_kind", None)
        return 1 + (len(list(of_kind("round.done"))) if of_kind else 0)

    def target(self, tag: str) -> tuple[str, int] | None:
        """(model, open round) for a call this change routes, else None."""
        r = self.open_round()
        if matches(tag, EXPLORE_TAGS) and r in self.explore_rounds:
            return self.model, r
        if self.finalize and matches(tag, (FINALIZE_TAG,)):
            return self.model, r
        return None

    def route(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        tag = str(kwargs.get("tag") or "")
        hit = self.target(tag)
        if hit is None or kwargs.get("model"):
            return kwargs
        model, r = hit
        self.routed[f"r{r} {tag}"] += 1
        log = getattr(self.trace, "log", None)
        if log is not None:
            log(EVENT, round=r, tag=tag, model=model)
        return {**kwargs, "model": model}

    def summary(self) -> dict[str, Any]:
        return {"model": self.model, "explore_rounds": list(self.explore_rounds), "finalize": self.finalize,
                "calls": dict(self.routed)}


class RoutedLLM:
    """The run's LLM, with `complete` and `converse` sent to the routed model where the
    router says so. Everything else passes through."""

    def __init__(self, inner: Any, router: Router) -> None:
        self._inner = inner
        self._router = router

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def complete(self, prompt: str, *args: Any, **kwargs: Any) -> Any:
        return await self._inner.complete(prompt, *args, **self._router.route(kwargs))

    async def converse(self, prompt: str, *args: Any, **kwargs: Any) -> Any:
        return await self._inner.converse(prompt, *args, **self._router.route(kwargs))


def install(ctx: Any, param: Any) -> tuple[Any, Router]:
    """The run's context with its LLM wrapped, and the router (for the run's summary)."""
    router = Router.from_params(ctx.trace, param)
    return replace(ctx, llm=RoutedLLM(ctx.llm, router)), router
