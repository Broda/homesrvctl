# Releasing homesrvctl

The published Python distribution name is `homesrvctl`. The CLI command remains `homesrvctl`.

## Source Of Truth

- Package version lives in `pyproject.toml` under `project.version`, mirrored in `homesrvctl/__init__.py` (`__version__`) and `uv.lock`.
- Release tags must use the form `vX.Y.Z`.
- The pushed tag must exactly match `project.version` and `homesrvctl.__version__`.

## Release Channel

- Public releases are published through GitHub Releases.
- Release artifacts are built as:
  - source distribution (`sdist`)
  - wheel
- Tagged releases publish to TestPyPI first and then to PyPI through trusted publishing.

## Release Notes

- GitHub Releases are created with GitHub-generated notes.
- Release notes are therefore derived from the changes included since the previous release.

## Release Steps

1. Update `project.version` in `pyproject.toml`, `__version__` in `homesrvctl/__init__.py`, and refresh `uv.lock` with `uv lock`.
2. Update `CHANGELOG.md` with the release heading and date.
3. Commit the version bump.
4. Create and push the matching tag, for example `v0.6.0`.
5. GitHub Actions will:
   - run `.github/workflows/ci.yml`
   - verify the tag matches `project.version`
   - build `sdist` and `wheel`
   - publish the built artifacts to TestPyPI through trusted publishing
   - publish the same built artifacts to PyPI through trusted publishing
   - create a GitHub Release and attach the built artifacts

## Local Release Verification

Before tagging, run:

```bash
uv sync --frozen --extra dev
uv run ruff check homesrvctl tests
uv run python -m compileall -q homesrvctl tests
uv run pytest -q
uv build
```
