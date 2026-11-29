# Lexicon

An Anki add-on that creates Japanese vocabulary reading and audio cards.
See [add-on configuration](addon/config.md) for card fields and API settings.

## Local development

The scripts require macOS, `pyenv`, `pyenv-virtualenv`, and Python 3.13.
Run the install, test, and deploy targets in the [Makefile](Makefile) from the
repository root.

`make install` **deletes and recreates** `lexicon3.13` and upgrades both dependency
locks. It runs in a subshell, so run `pyenv activate lexicon3.13` before deploying:
the build uses `pip` from your active environment.

`make deploy` installs to
`~/Library/Application Support/Anki2/addons21/lexicon`. Restart Anki to load changes.

## Dependency compatibility

Keep development versions aligned with the Anki release you target. Anki/Qt pins
live in [`requirements-dev.in`](requirements/requirements-dev.in); Python is set
in the [upgrade script](scripts/upgrade_dependencies.sh), [Makefile](Makefile), and
[CI](.github/workflows/lexicon_pipeline.yml).

Edit direct dependencies in [`requirements/*.in`](requirements/); `make install`
regenerates the `.txt` locks. Only production dependencies are bundled; Anki
supplies `aqt`, `anki`, and Qt at runtime. Check upgrades in Anki after running
the tests.
