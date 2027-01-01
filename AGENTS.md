# Agent Instructions

## Project Overview & Stack

Python drivers to connect to a Honu database and interact with its collections and
objects.

- Language: Python 3.12+ (see `pyproject.toml` for the exact toolchain).
- Architecture: Python library in the `honu/` directory, tests in the `tests/`
  directory.
- Reference implementation: the Go client in
  [rotationalio/honu](https://github.com/rotationalio/honu) (`pkg/client`) defines
  how the client behaves: the DSNs it accepts, the requests it sends, and the errors
  it reports. Match it unless a story says otherwise.
- Lani encoding must pass every golden test vector published at
  https://honudb.dev/lani/golden.zip.

## Commands

- Set up the environment: `uv sync`
- Test all: `uv run pytest`
- Test one: `uv run pytest tests/test_example.py::test_name`
- Integration tests: `scripts/devcerts.sh`, `docker compose --profile integration up -d`,
  then `HONU_INTEGRATION=1 uv run pytest -m integration` (skipped without the variable;
  see README.md)
- Lint: `uv run ruff check .`
- Format: `uv run ruff format .` (CI runs `uv run ruff format --check .`)
- Type check: `uv run basedpyright`
- Spell check: `cspell lint --no-progress "**"`
- Build: `uv build`

## Python Conventions

- Add type hints to every function and method: each parameter and the return value,
  in `honu/` and `tests/` alike (test functions may leave out `-> None`). Annotate
  class attributes too. `ruff check` enforces the function rules and `basedpyright`
  checks the types.
- Prefer abstract types for parameters (`Iterable`, `Mapping` from
  `collections.abc`) and concrete types for return values.
- Define exceptions in `honu/exceptions.py`, all subclassing a base `HonuError`, and
  raise them rather than built-in exceptions. A subpackage that must not import the
  rest of `honu`, such as `honu/lani`, defines its own in its `exceptions.py`, which
  imports only `HonuError`; export them from `honu` with the others. Because that
  module imports `honu/exceptions.py`, `honu/exceptions.py` must import such a
  subpackage inside the function that uses it, not at the top of the module.
- An exception may also subclass a built-in exception where that helps callers, for
  example `class NotFound(APIError, LookupError)`. Avoid KeyError as a base: it
  quotes the message when the exception is printed.
- Change dependencies with `uv add` or `uv remove` and commit `uv.lock`; CI runs
  `uv sync --locked`, which fails if the lock file is out of date.
- The version is in two places. To release, bump it in `pyproject.toml` with
  `uv version --bump`, then change `__version__` in `honu/__init__.py` to match; a
  test checks that the two agree. Then follow the Release section of `README.md`:
  publishing a GitHub release tagged `v` and the version uploads it to PyPI.
- Update this file when project conventions change.

## Testing Rules

- Find the CI plan in the `.github/workflows` folder.
- Add tests to the `tests/` directory with the same general folder structure as the
  `honu/` directory, in files named `test_*.py`.
- Prefer parametrized tests (`@pytest.mark.parametrize`) with an `id` for each case.
  Use the `subtests` fixture only when the cases are loaded at run time (such as the
  lani golden vectors) or share expensive setup.
- Add a regression test for every bug fix when practical.

## Documentation

- Use `cspell` to check spelling, and maintain `cspell.json` with the words and
  identifiers that `cspell` does not recognize. Keep its lists in alphabetical order
  and include only words this repository uses.
- Write documentation for the reader: short sentences and concrete examples. Use the
  `readable-prose` skill if your agent has it.
- Put developer documentation (general instructions, information, and setup) in
  `README.md`.
- User documentation is on https://honudb.dev (`docs/` in rotationalio/honu). When
  a change affects users, update it there and any matching script in `examples/`.

## PR Instructions

- We use Shortcut for project management. Shortcut stories are referred to as
  SC-XXXX, where XXXX is the story number.
- When working on a Shortcut story, name the branch `sc-XXXX/feature`, where XXXX is
  the story number and `feature` is a short, slugified description of the feature.
- When working on a Shortcut story, add "FIXES SC-XXXX" to the body of each commit
  message.
- When starting a story, add it to the current sprint, add an owner if it has none,
  and move it to "Working on it". If no sprint is running, leave the story out of a
  sprint and say so.
- Every story being worked on needs an estimate of 1, 2, 3, 5, or 8 points. This
  scale overrides any other scale an agent's tools suggest.
- Start commit subjects and PR titles with a bracket prefix for the type of change:
  [FEAT] for features, [FIX] for bug fixes, or [CHORE], [DOCS], [STYLE],
  [REFACTOR], [PERF], or [TEST] where appropriate. This is not the `feat:` style of
  conventional commits.
- Before committing, run `uv run ruff check .`, `uv run ruff format .`,
  `uv run basedpyright`, `uv run pytest`, and `cspell lint --no-progress "**"`, and
  fix what fails.

## Git and Attribution

- Don't stage or commit anything unless I explicitly ask you to. Saying "next step",
  or running a skill whose purpose is to commit, counts as asking.
- Never add attribution to commits, pull requests, or drafted text. That means no
  "Generated with ..." footers and no Co-Authored-By trailers.
- Never commit secrets such as `.env` files or local `*.db` databases.
- All git commits must be signed; prompt the user to unlock the GPG agent if needed.

## Improve These Instructions

Suggest improvements only when a task reveals a concrete, reusable gap or conflict.
Explain the proposed change and ask before editing unless already requested.
Otherwise stay silent: do not announce "no improvements," invent suggestions, or
repeat guidance already captured here. Keep this general so that any local or remote
agent can use it as a reference, no matter the provider.
