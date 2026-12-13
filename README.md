# Honu Python Drivers

**Python driver and API client for the Honu replicated database.**

## Development

pyhonu supports Python 3.12 and later, and uses [uv](https://docs.astral.sh/uv/) to manage its environment and build the package.

```bash
# Create a virtual environment with the package and its development dependencies
uv sync

# Run the tests
uv run pytest

# Lint and format the code
uv run ruff check .
uv run ruff format .

# Check the types
uv run basedpyright

# Build the source distribution and wheel into dist/
uv build
```

To release a new version, bump it in `pyproject.toml` (for example with `uv version --bump minor`), then change `__version__` in `honu/__init__.py` to match. A test fails if the two disagree.
