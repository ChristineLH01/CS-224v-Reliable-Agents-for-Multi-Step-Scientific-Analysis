"""Adapted SHELDON: baseline SHELDON plus the changes switched on by name.

Each change to SHELDON has a name in ADAPTATIONS and can be switched on alone (to measure
that change) or together with the others (`all`, the adapted SHELDON as a whole). With
none on, the driver runs SHELDON's own method, so the baseline never goes through this
package.

  method.py              the adapted method: SHELDON's run loop, copied verbatim, with one
                         marked hook per change
  early_stop.py          `early_stop`: end the run at a round boundary once the case is closed
  coordinated_tests.py   `coordinated_tests`: the tests of a round build on what the attempt
                         already has and work around each other
  routed_calls.py        `routed_calls`: round 1's explore and finalize go to a stronger model;
                         every other call stays on the run's model
  plan_keeps_question.py `plan_keeps_question`: a plan split that moved the question out of
                         `situation` is undone (ported from experiments/silin, 9793c20; SHELDON's
                         plan stage accepts any split whose situation is long enough)

This module imports nothing from SHELDON, so the registry can be read without it.
bmbench keeps its own copy of the names (bmbench.config.SHELDON_ADAPTATIONS); a test
keeps the two equal.
"""

from __future__ import annotations

from typing import Any

#: Every change implemented so far, in the order they were added.
ADAPTATIONS = ("early_stop", "coordinated_tests", "routed_calls", "plan_keeps_question")
#: What `all` means: the adapted SHELDON, every change above.
ALL = ADAPTATIONS
#: The SHELDON method name the adapted method is registered under.
METHOD = "sheldon_adapted"


def resolve(names: Any) -> list[str]:
    """The explicit list a config's `adaptations` means: `all` expanded (to ALL), unknown
    names refused, duplicates dropped, in registry order (so the same set always reads the same)."""
    if isinstance(names, str):
        names = [names]
    given = [str(n).strip() for n in (names or []) if str(n).strip()]
    unknown = [n for n in given if n != "all" and n not in ADAPTATIONS]
    if unknown:
        raise ValueError(f"unknown SHELDON adaptation(s): {', '.join(unknown)}; "
                         f"known: {', '.join(ADAPTATIONS)} (or all)")
    wanted = (set(given) - {"all"}) | (set(ALL) if "all" in given else set())
    return [n for n in ADAPTATIONS if n in wanted]
