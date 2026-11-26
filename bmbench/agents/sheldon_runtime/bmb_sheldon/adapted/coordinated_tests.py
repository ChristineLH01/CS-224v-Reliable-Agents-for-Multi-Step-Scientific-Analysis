"""`coordinated_tests`: the tests of a round build on what the run already has and work
around each other.

SHELDON tests each chosen hypothesis in a tool loop of its own (`candidate_analysis`),
several at once, all in one working folder. A test is given the task, its hypothesis and
its own earlier iterations' notes: not the observations gathered so far, not what earlier
stages downloaded or looked up, not the files they left, and not the retrieval id of a
command it ran, although it is asked to cite those ids. So it reads SHELDON's raw retrieval
log back one shell call at a time, downloads and queries again what others already have,
writes over its neighbours' files, and holds the round without knowing the others are done.

Four changes, all at the test stage:

  brief    the test prompt ends with what the attempt already has: the observations so far
           (SHELDON's own rendering, with their retrieval ids and verdicts), the downloads
           and lookups already made (from SHELDON's record: retrieval id, URL, outcome, files
           written), the input files, and the files earlier stages and tests wrote
  ids      each command result starts with the id SHELDON records it under, e.g. `[r57]`
  folders  each test's shell opens in a folder of its own, `<workspace>/tests/r<round>-<h>`
           (with `data/` linked in), kept across the test's iterations
  grace    once every other test of the round has finished and GRACE_S has passed, each
           further result the last test gets says that the round is waiting on it and asks
           it to finish the check it is on and submit; nothing is stopped or refused

Hypotheses, stage order, iterations, call allowances, verdict rules and finalize stay
SHELDON's own. The test stage is entered through SHELDON's `candidate_analysis.run_all`,
which `install` points at `Coordinator.run_all` for the run: the same steps (a test pins
SHELDON's version), with each test in a scope of its own. Other stages are unchanged.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import dataclasses
import os
import re
import stat
import time
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from sheldon.core.probes import ProbeResult, ProbeSet
from sheldon.core.types import Usage
from sheldon.methods.sheldon import candidate_analysis

NAME = "coordinated_tests"
#: how long the last test of a round may run on after every other test has finished
GRACE_S = 7 * 60
TESTS_DIR = "tests"
#: the brief's size: observations (characters), downloads and lookups, input files and
#: files written earlier (entries)
BRIEF_OBSERVATION_CHARS = 16_000
BRIEF_LOOKUPS, BRIEF_INPUTS, BRIEF_FILES = 40, 30, 40
#: files looked at when listing the workspace; a test that unpacks a big tree stops the walk
WALK_LIMIT = 5000
EVENT_BRIEF, EVENT_GRACE = f"{NAME}.brief", f"{NAME}.grace"

WAITING = ("[The other tests of this round finished more than {minutes} minutes ago, and the round is "
           "waiting on this test: finish the check you are on and submit.]")
URL = re.compile(r"(?:https?|ftp)://[^\s'\"<>)\\]+")


@dataclass
class Scope:
    """One test: a chosen hypothesis tested over SHELDON's local iterations."""

    round: int
    hypothesis: str
    folder: Path
    #: when the grace window passed with this test still running
    overdue_at: float | None = None
    #: results that carried the reminder
    reminded: int = 0
    done_at: float | None = None


#: the test the running task belongs to (None outside the test stage)
_current: ContextVar[Scope | None] = ContextVar("bmb_coordinated_test", default=None)


def current() -> Scope | None:
    return _current.get()


# -- the brief ----------------------------------------------------------------------------


def _size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


def _files(root: Path, skip: set[Path]) -> tuple[list[tuple[float, str, int]], bool]:
    """(mtime, path relative to `root`, size) of the files under `root`, hidden names,
    symlinks, partial downloads and the folders in `skip` left out; and whether the walk
    stopped at WALK_LIMIT."""
    out: list[tuple[float, str, int]] = []
    if not root.is_dir():
        return out, False
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and here / d not in skip
                             and not (here / d).is_symlink())
        for name in sorted(filenames):
            if name.startswith(".") or name.endswith((".lock", ".part")):
                continue
            p = here / name
            try:
                st = p.lstat()
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                continue
            out.append((st.st_mtime, str(p.relative_to(root)), st.st_size))
            if len(out) >= WALK_LIMIT:
                return out, True
    return out, False


def render_observations(state: Any, hypothesis: str, limit: int = BRIEF_OBSERVATION_CHARS) -> tuple[str, int, int]:
    """SHELDON's rendering of the observations so far, within `limit` characters: those with
    a verdict on the hypothesis under test first, then the newest. Returned in SHELDON's
    order, with how many were shown and how many left out."""
    obs = list(state.observations.values())
    if not obs:
        return "(none yet)", 0, 0
    rendered = {o.id: state.render_observation(o) for o in obs}
    order = [o for o in reversed(obs) if hypothesis in (o.verdicts or {})] + \
            [o for o in reversed(obs) if hypothesis not in (o.verdicts or {})]
    chosen, used = set(), 0
    for o in order:
        n = len(rendered[o.id]) + 1
        if used + n > limit:
            continue
        chosen.add(o.id)
        used += n
    text = "\n".join(rendered[o.id] for o in obs if o.id in chosen)
    left = len(obs) - len(chosen)
    if left:
        text += f"\n({left} older observation{'s' if left > 1 else ''} left out for length)"
    return text, len(chosen), left


def render_lookups(record: list[Any], workspace: Path, limit: int = BRIEF_LOOKUPS) -> tuple[str, int]:
    """The commands that reached a URL so far, newest first, from SHELDON's own record: the
    retrieval id, the first URL, the outcome, and the files written (or where the output is)."""
    rows: list[str] = []
    for r in reversed(record):
        if getattr(r.probe, "name", "") != "run_shell":
            continue
        urls = list(dict.fromkeys(URL.findall(str((r.arguments or {}).get("command", "")))))
        if not urls:
            continue
        ev = r.result.evidence[0] if r.result.evidence and isinstance(r.result.evidence[0], dict) else {}
        code = ev.get("exit")
        if str(r.result.summary or "").startswith("timed out"):
            outcome = "timed out"
        elif not r.result.ok or code not in (0, None):
            outcome = f"failed (exit {code})" if code is not None else "failed"
        else:
            cwd = Path(getattr(r.probe, "cwd", None) or workspace)
            files = []
            for p in ev.get("changed") or []:
                full = (cwd / p).resolve()
                with contextlib.suppress(ValueError):
                    full = full.relative_to(workspace)
                files.append(str(full))
            shown = ", ".join(files[:3]) + (f" (+{len(files) - 3} more)" if len(files) > 3 else "")
            outcome = f"ok, wrote {shown}" if files else f"ok, output in [{r.id}]"
        url = urls[0] if len(urls[0]) <= 150 else urls[0][:147] + "..."
        if len(urls) > 1:
            url += f" (+{len(urls) - 1} more URL{'s' if len(urls) > 2 else ''})"
        rows.append(f"- [{r.id}] {url}: {outcome}")
        if len(rows) >= limit:
            break
    return "\n".join(rows) or "(none yet)", len(rows)


BRIEF = """

## What this attempt already has

Earlier stages and tests found the following. Build on it rather than finding it again,
but treat it as evidence to check against your own results, not as conclusions: you are
still testing {hypothesis}.

**Observations so far**, each with the retrieval ids it rests on and its verdicts:

{observations}

**Downloads and lookups already made** (newest first). Reuse the files, or read an earlier
result in `$SHELDON_RETRIEVALS/<id>.json`, rather than fetching it again:

{lookups}

**Input files** (in `{data}`):

{inputs}

**Files written earlier in this attempt** (newest first, paths under `{workspace}`):

{written}

**Working alongside the other tests**

- Your shell starts in your own folder, `{folder}`, where `data/` is the input folder.
  Write your files there. Read other tests' files, but do not change them.
- Each command's result starts with its retrieval id, such as `[r57]`. Cite those ids, and
  the ids above, in your observations; there is no need to look them up in
  `$SHELDON_RETRIEVALS`.
"""


# -- the coordinator ------------------------------------------------------------------------


@dataclass
class Coordinator:
    workspace: Path
    trace: Any
    #: SHELDON's record of every retrieval, shared with the run's probe set
    record: list[Any] = field(default_factory=list)
    grace_s: float = GRACE_S
    run: Any = None
    briefs: int = 0
    overdue: list[Scope] = field(default_factory=list)
    _saved_run_all: Any = None

    @property
    def tests_root(self) -> Path:
        return self.workspace / TESTS_DIR

    def patch(self) -> None:
        self._saved_run_all = candidate_analysis.run_all
        candidate_analysis.run_all = self.run_all

    def unpatch(self) -> None:
        if self._saved_run_all is not None:
            candidate_analysis.run_all = self._saved_run_all
            self._saved_run_all = None

    # -- one test: its scope, folder and shell -----------------------------------------------

    def scope_for(self, round_i: int, hypothesis: str) -> Scope:
        folder = self.tests_root / f"r{round_i}-{hypothesis}"
        folder.mkdir(parents=True, exist_ok=True)
        data, link = self.workspace / "data", folder / "data"
        if data.is_dir() and not link.exists() and not link.is_symlink():
            with contextlib.suppress(OSError):
                link.symlink_to(data, target_is_directory=True)
        return Scope(round_i, hypothesis, folder)

    @staticmethod
    def shell_for(shell: Any, scope: Scope) -> Any:
        """SHELDON's `run_shell`, opened in the test's folder."""
        own = copy.copy(shell)
        own.cwd = str(scope.folder)
        return own

    def brief(self, scope: Scope, tag: str = "") -> str:
        state = getattr(self.run, "state", None)
        observations, shown, left = render_observations(state, scope.hypothesis) if state is not None \
            else ("(none yet)", 0, 0)
        lookups, n_lookups = render_lookups(self.record, self.workspace)
        data = self.workspace / "data"
        inputs, _ = _files(data, set())
        written, cut = _files(self.workspace, {data})
        written.sort(key=lambda f: f[0], reverse=True)
        more = len(written) - BRIEF_FILES
        lines = [f"- {p} ({_size(n)})" for _t, p, n in written[:BRIEF_FILES]]
        if more > 0 or cut:
            lines.append(f"- ... and {'more than ' if cut else ''}{max(more, 0)} more")
        text = BRIEF.format(
            hypothesis=scope.hypothesis, observations=observations, lookups=lookups, data=data,
            inputs="\n".join(f"- {p} ({_size(n)})" for _t, p, n in inputs[:BRIEF_INPUTS])
                   + (f"\n- ... and {len(inputs) - BRIEF_INPUTS} more" if len(inputs) > BRIEF_INPUTS else "")
                   or "(none)",
            workspace=self.workspace, written="\n".join(lines) or "(none yet)", folder=scope.folder)
        self.briefs += 1
        self.trace.log(EVENT_BRIEF, round=scope.round, hypothesis=scope.hypothesis, tag=tag, observations=shown,
                       observations_left_out=left, lookups=n_lookups, files=len(written), chars=len(text))
        return text

    # -- the test stage ------------------------------------------------------------------------

    async def run_all(self, run: Any, hids: list[str]) -> Usage:
        """SHELDON's `candidate_analysis.run_all`: every chosen hypothesis at once (or one
        after another), the usage summed. Here each test runs in a scope of its own, and
        the grace window watches the last one."""
        self.run = run
        hs = [run.state.hypotheses[h] for h in hids if h in run.state.hypotheses]
        scopes = [self.scope_for(run.round, h.id) for h in hs]
        if run.param("candidate_analysis_concurrent", True):
            tasks = [asyncio.create_task(self._one(run, h, s)) for h, s in zip(hs, scopes)]
            watcher = asyncio.create_task(self._grace(scopes, tasks)) if len(tasks) > 1 else None
            try:
                results = await asyncio.gather(*tasks)
            finally:
                if watcher is not None:
                    watcher.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await watcher
        else:
            results = [await self._one(run, h, s) for h, s in zip(hs, scopes)]
        usage = Usage()
        for u in results:
            usage += u
        return usage

    async def _one(self, run: Any, h: Any, scope: Scope) -> Usage:
        token = _current.set(scope)
        try:
            return await candidate_analysis.one(run, h)
        finally:
            _current.reset(token)
            scope.done_at = time.monotonic()

    async def _grace(self, scopes: list[Scope], tasks: list[asyncio.Task]) -> None:
        while sum(not t.done() for t in tasks) > 1:
            await asyncio.wait([t for t in tasks if not t.done()], return_when=asyncio.FIRST_COMPLETED)
        left = [(s, t) for s, t in zip(scopes, tasks) if not t.done()]
        if not left:
            return
        scope, task = left[0]
        done, _ = await asyncio.wait([task], timeout=self.grace_s)
        if done:
            return
        scope.overdue_at = time.monotonic()
        self.overdue.append(scope)
        self.trace.log(EVENT_GRACE, round=scope.round, hypothesis=scope.hypothesis, after_s=self.grace_s)

    def summary(self) -> dict[str, Any]:
        return {"grace_s": self.grace_s, "briefs": self.briefs,
                "overdue_tests": [{"round": s.round, "hypothesis": s.hypothesis, "reminded": s.reminded,
                                   "ran_on_s": round(s.done_at - s.overdue_at, 1) if s.done_at else None}
                                  for s in self.overdue]}


# -- what the tests see: the shell and the model --------------------------------------------


class CoordinatedProbes(ProbeSet):
    """SHELDON's probe set. Inside a test, `run_shell` opens in the test's folder, each
    result starts with its retrieval id, and, past the grace window, says the round is waiting."""

    coordinator: Coordinator
    _scope: Scope | None = None

    @classmethod
    def wrap(cls, tools: ProbeSet, coordinator: Coordinator) -> CoordinatedProbes:
        new = cls(record=tools.record)
        new.probes = tools.probes
        new.record_dir = tools.record_dir
        new.coordinator = coordinator
        return new

    def view(self, exclude: set[str] | None = None) -> CoordinatedProbes:
        return CoordinatedProbes.wrap(super().view(exclude), self.coordinator)

    async def dispatch(self, name: str, arguments: dict[str, Any]) -> ProbeResult:
        scope = current()
        if scope is None or name != "run_shell" or name not in self.probes:
            return await super().dispatch(name, arguments)
        if self._scope is not scope:  # a view serves one stage call: one test
            self.probes = {**self.probes, name: self.coordinator.shell_for(self.probes[name], scope)}
            self._scope = scope
        result = await super().dispatch(name, arguments)
        rid = next((r.id for r in reversed(self.record) if r.result is result), "")
        head = f"[{rid}] " if rid else ""
        if scope.overdue_at is not None:
            scope.reminded += 1
            head = f"{WAITING.format(minutes=round(self.coordinator.grace_s / 60))}\n{head}"
        # the record keeps SHELDON's result; only what the model is shown carries the id
        return dataclasses.replace(result, summary=head + result.summary) if head else result


class BriefingLLM:
    """The run's model, with the brief added to the prompt of every test call."""

    def __init__(self, inner: Any, coordinator: Coordinator) -> None:
        self.inner = inner
        self.coordinator = coordinator

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    async def converse(self, prompt: str, *args: Any, **kwargs: Any) -> Any:
        scope, tag = current(), str(kwargs.get("tag") or "")
        if scope is not None and tag.startswith("candidate_analysis."):
            prompt = prompt + self.coordinator.brief(scope, tag)
            if scope.overdue_at is not None:  # a further iteration of a test the round is waiting on
                prompt += "\n\n" + WAITING.format(minutes=round(self.coordinator.grace_s / 60))
        return await self.inner.converse(prompt, *args, **kwargs)


def install(ctx: Any, grace_s: float = GRACE_S) -> tuple[Any, Coordinator]:
    """The run's context with coordinated tests, and the coordinator (call `unpatch` after)."""
    tools = ctx.tools
    if tools is None or "run_shell" not in tools.probes or not getattr(tools.probes["run_shell"], "cwd", None):
        raise ValueError(f"{NAME} needs SHELDON's run_shell with a working folder")
    workspace = Path(tools.probes["run_shell"].cwd).resolve()
    coordinator = Coordinator(workspace=workspace, trace=ctx.trace, record=tools.record, grace_s=grace_s)
    coordinator.patch()
    return replace(ctx, tools=CoordinatedProbes.wrap(tools, coordinator), llm=BriefingLLM(ctx.llm, coordinator)), \
        coordinator
