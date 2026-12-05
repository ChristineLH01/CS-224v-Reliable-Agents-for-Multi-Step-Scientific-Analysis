"""BioMysteryBench problems and data: download, extract, load.

Two datasets are released (`preview`, `full`); `mini` and `heldout` are our fixed selections from
`full` (SUBSETS) and share its download, so their data sits under `data/full/`.

Layout under `data/<released dataset>/`:

    meta/problems.csv      id, question, answer_rubric, allowed_domains, human_solvable
    meta/README.md, meta/CHANGELOG.md
    problems/<id>/...      that problem's data files, as the agent will see them

`meta/` holds the answer rubrics. Nothing under it is ever mounted into a sandbox:
the runner hands an agent `Problem.public()`, and only `problems/<id>/` is mounted.
"""

from __future__ import annotations

import csv
import os
import shutil
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

from bmbench.config import resolve

REPOS = {
    "preview": "Anthropic/BioMysteryBench-preview",
    "full": "Anthropic/BioMysteryBench-full",
}
#: fixed selections from a released dataset: name -> (released dataset, problem ids in run order).
#: mini: the 5 preview problems and 5 more from the full set; 5 human-solvable, 5 human-hard.
#: heldout: 6 more from the full set, none in mini; 3 human-solvable, 3 human-hard. The
#: adaptations were developed on mini; heldout checks that they carry over to new problems.
SUBSETS = {
    "mini": ("full", ("hb002", "hb020", "recqgsfxqqodhjens", "hb024", "hb035",
                      "hb048", "rec5qx7nedrwk4zog", "hb010", "recaikavdwoimjy3b", "recsvhviava5okg19")),
    "heldout": ("full", ("rec4kcr3oroe3jc1j", "recmp75e1chtpzx3c", "hb013", "hb030", "hb050", "hb021")),
}
DATASETS = ("preview", "mini", "heldout", "full")
META_FILES = ("problems.csv", "README.md", "CHANGELOG.md")
PREPARED_MARKER = ".bmbench_prepared"
_SKIP_PARTS = {"__MACOSX", ".DS_Store"}


@dataclass(frozen=True)
class Problem:
    id: str
    question: str
    answer_rubric: str
    allowed_domains: tuple[str, ...]
    human_solvable: str  # "yes" | "no"

    def public(self) -> dict[str, object]:
        """What an agent may be told. Never the rubric."""
        return {
            "id": self.id,
            "question": self.question,
            "allowed_domains": list(self.allowed_domains),
        }


def released(name: str) -> str:
    """The released dataset `name` draws from: itself, or a subset's source."""
    if name in SUBSETS:
        return SUBSETS[name][0]
    if name not in REPOS:
        raise ValueError(f"unknown dataset {name!r}; one of {', '.join(DATASETS)}")
    return name


def dataset_dir(name: str, root: str | Path = "data") -> Path:
    return resolve(root) / released(name)


def problem_data_dir(name: str, problem_id: str, root: str | Path = "data") -> Path:
    return dataset_dir(name, root) / "problems" / problem_id


def parse_domains(raw: str) -> tuple[str, ...]:
    out: list[str] = []
    for part in (raw or "").replace(";", ",").replace("\n", ",").split(","):
        d = part.strip().lower()
        for prefix in ("https://", "http://"):
            d = d.removeprefix(prefix)
        d = d.strip("/").lstrip("*.").strip(".")
        if d and d not in out:
            out.append(d)
    return tuple(out)


def load_problems(name: str, root: str | Path = "data") -> list[Problem]:
    """Every problem of `name`, a subset's in its own order."""
    path = dataset_dir(name, root) / "meta" / "problems.csv"
    if not path.is_file():
        raise FileNotFoundError(f"{path} not found; run `bmbench prepare --dataset {name}` first")
    csv.field_size_limit(sys.maxsize)
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    problems = []
    for row in rows:
        problems.append(
            Problem(
                id=row["id"].strip(),
                question=row["question"].strip(),
                answer_rubric=row["answer_rubric"].strip(),
                allowed_domains=parse_domains(row.get("allowed_domains", "")),
                human_solvable=(row.get("human_solvable") or "").strip().lower(),
            )
        )
    if name in SUBSETS:
        problems = select_problems(problems, list(SUBSETS[name][1]))
    return problems


def select_problems(
    problems: list[Problem], ids: list[str] | None = None, human_solvable: str | None = None
) -> list[Problem]:
    if ids:
        by_id = {p.id: p for p in problems}
        missing = [i for i in ids if i not in by_id]
        if missing:
            raise KeyError(f"unknown problem id(s): {', '.join(missing)}")
        problems = [by_id[i] for i in ids]
    if human_solvable:
        problems = [p for p in problems if p.human_solvable == human_solvable.lower()]
    return problems


# -- download / extract ------------------------------------------------------


def safe_extract(zip_path: Path, dest: Path, only_top: set[str] | None = None) -> list[str]:
    """Extract without zip-slip, skipping macOS metadata. Returns top-level names.

    `only_top`: extract only members whose first path component is in this set.
    """
    dest = dest.resolve()
    tops: set[str] = set()
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            parts = [p for p in Path(info.filename).parts if p not in ("", ".")]
            if not parts or any(p in _SKIP_PARTS or p.startswith("._") for p in parts):
                continue
            if only_top is not None and parts[0] not in only_top:
                continue
            target = (dest / Path(*parts)).resolve()
            if target != dest and dest not in target.parents:
                raise ValueError(f"unsafe path in {zip_path.name}: {info.filename!r}")
            tops.add(parts[0])
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out, length=16 * 1024 * 1024)
    return sorted(tops)


def _flatten_single_dir(problem_dir: Path) -> None:
    """`problems/<id>/<id>/files` -> `problems/<id>/files` when a zip wraps its files."""
    entries = [e for e in problem_dir.iterdir() if e.name != PREPARED_MARKER]
    if len(entries) == 1 and entries[0].is_dir():
        inner = entries[0]
        for child in inner.iterdir():
            shutil.move(str(child), problem_dir / child.name)
        inner.rmdir()


def _hf_download(repo: str, filename: str, local_dir: Path, token: str | None) -> Path:
    from huggingface_hub import hf_hub_download  # noqa: PLC0415 - optional at import time

    return Path(
        hf_hub_download(
            repo_id=repo,
            filename=filename,
            repo_type="dataset",
            local_dir=str(local_dir),
            token=token,
        )
    )


def _dirs(name: str, root: str | Path) -> tuple[Path, Path, Path]:
    base = dataset_dir(name, root)
    meta, pdir, dl = base / "meta", base / "problems", base / "_download"
    for d in (meta, pdir, dl):
        d.mkdir(parents=True, exist_ok=True)
    return meta, pdir, dl


def prepare(
    name: str,
    root: str | Path = "data",
    ids: list[str] | None = None,
    token: str | None = None,
    force: bool = False,
    keep_zips: bool = False,
) -> list[str]:
    """Download problems + data for `name` and extract each problem's data. Returns prepared ids."""
    prepare_meta(name, root, token)
    return prepare_problems(name, root, ids, token, force=force, keep_zips=keep_zips)


def prepare_meta(name: str, root: str | Path = "data", token: str | None = None) -> None:
    """problems.csv (questions, rubrics, allowed domains) plus the dataset's README."""
    repo = REPOS[released(name)]
    meta, _pdir, dl = _dirs(name, root)
    token = token or os.environ.get("HF_TOKEN") or None
    for fn in META_FILES:
        try:
            src = _hf_download(repo, fn, dl, token)
            shutil.copyfile(src, meta / fn)
        except Exception as e:  # noqa: BLE001 - README/CHANGELOG are optional
            if fn == "problems.csv":
                raise RuntimeError(
                    f"could not download problems.csv from {repo}: {e}\n"
                    + ("(the full set is gated: accept its terms on Hugging Face and set HF_TOKEN)"
                       if released(name) == "full" else "")
                ) from e
            print(f"  note: {fn} not downloaded ({e})")


def prepare_problems(
    name: str,
    root: str | Path = "data",
    ids: list[str] | None = None,
    token: str | None = None,
    force: bool = False,
    keep_zips: bool = False,
) -> list[str]:
    """Download and extract each problem's data (the full set: one zip per problem)."""
    from huggingface_hub.errors import EntryNotFoundError, RemoteEntryNotFoundError  # noqa: PLC0415

    repo = REPOS[released(name)]
    _meta, pdir, dl = _dirs(name, root)
    token = token or os.environ.get("HF_TOKEN") or None
    problems = load_problems(name, root)
    wanted = ids or [p.id for p in problems]
    todo = [i for i in wanted if force or not (pdir / i / PREPARED_MARKER).exists()]
    if not todo:
        print(f"{name}: all {len(wanted)} requested problems already prepared")
        return wanted

    if released(name) == "preview":
        archive = _hf_download(repo, "data.zip", dl, token)
        for i in todo:
            if (pdir / i).exists():
                shutil.rmtree(pdir / i)
        safe_extract(archive, pdir, only_top=set(todo))
        for i in todo:
            if not (pdir / i).is_dir():
                print(f"  warning: {i} has no data in data.zip")
                (pdir / i).mkdir(parents=True, exist_ok=True)
            (pdir / i / PREPARED_MARKER).touch()
            print(f"  prepared {i}")
        if not keep_zips:
            archive.unlink(missing_ok=True)
    else:
        for i in todo:
            target = pdir / i
            if target.exists():
                shutil.rmtree(target)
            target.mkdir(parents=True)
            try:
                archive = _hf_download(repo, f"data/{i}.zip", dl, token)
            except (EntryNotFoundError, RemoteEntryNotFoundError) as e:  # a problem may ship no data
                print(f"  warning: no data archive for {i} ({e})")
                (target / PREPARED_MARKER).touch()
                continue
            safe_extract(archive, target)
            _flatten_single_dir(target)
            (target / PREPARED_MARKER).touch()
            if not keep_zips:
                archive.unlink(missing_ok=True)
            print(f"  prepared {i}")
    return wanted


def dir_size(path: Path) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for fn in files:
            try:
                total += os.lstat(os.path.join(dirpath, fn)).st_size
            except OSError:
                pass
    return total


def list_input_files(path: Path) -> list[str]:
    """Relative paths of the files an agent is handed (marker excluded)."""
    out = []
    for dirpath, _dirs, files in os.walk(path):
        for fn in files:
            if fn == PREPARED_MARKER:
                continue
            out.append(os.path.relpath(os.path.join(dirpath, fn), path))
    return sorted(out)
