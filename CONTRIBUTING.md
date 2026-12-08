# Contributing

## Development workflow

1. Create a short-lived branch from `main`.
2. Run `make bootstrap` once, then `make check` before every pull request.
3. For reporting changes, exercise empty and populated Today views with local fixtures. For menu-bar changes, minimize the window, reopen it from the clock, and check that the automation keeps running.
4. Never commit `config.json`, browser profiles, screenshots, logs, or audit databases.
5. Update the unreleased entry in `CHANGELOG.md` and the corresponding instructions in `README.md` for user-visible changes.

## Versioning

The project follows Semantic Versioning:

- patch: fixes with no workflow change;
- minor: backward-compatible features;
- major: incompatible configuration or behavior changes.

Release tags use the form `vMAJOR.MINOR.PATCH` and must match `VERSION`.

