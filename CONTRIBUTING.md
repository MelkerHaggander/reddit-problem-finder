# Contributing

Error reports, suggestions and code are welcome, in English or Swedish. Everyone who takes part follows the [code of conduct](CODE_OF_CONDUCT.md).

| You want to | Go to |
|:---|:---|
| Ask how something works | [Discussions](https://github.com/MelkerHaggander/forum-problem-finder/discussions) |
| Report an error, suggest a forum or suggest something new | [New issue](https://github.com/MelkerHaggander/forum-problem-finder/issues/new/choose) |
| Report a security hole | [In private](SECURITY.md), not in an issue |
| Change the code or the texts | A pull request. For anything larger than a small fix, open an issue first, so that you do not work in vain. |

## Set up the project

You need [Git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/). uv fetches Python and the libraries the first time you run something.

```bash
git clone https://github.com/MelkerHaggander/forum-problem-finder.git
cd forum-problem-finder
uv run --extra dev pytest
```

| Command | Does |
|:---|:---|
| `uv run --extra dev pytest` | Runs all tests in a minute or two, without internet, keys or cost |
| `uv run --extra dev ruff check --fix .` | Finds faults in the code and fixes what it can |
| `uv run --extra dev ruff format .` | Gives the code the same layout everywhere |
| `uv run fpf` | Starts the app from your copy |
| `uv run fpf analyze --demo --out test-home` | Runs the whole analysis on made-up texts with a simulated model |

If you also use the app for real, set the environment variable `FPF_HOME` to a folder such as `test-home` while you develop. Then your own analyses are left alone.

[Architecture](docs/architecture.md) tells which folder does what, and [how to add](docs/architecture.md#change-or-extend) a forum, an AI provider, a source or a language. [Decisions](docs/decisions.md) gives the reasons behind the design.

## What a good change looks like

- It does one thing, and the pull request says what and why.
- New behaviour has a test that calls neither the internet nor an AI model. `tests/fake_forums.py` and `tests/helpers.py` stand in for them.
- Texts in the app stand in `src/fpf/resources/ui.yaml` and `text.yaml`, in Swedish and English. If you do not know Swedish, write the English in both places and say so in the pull request.
- Words are plain and sentences short. The reader may be new to computers.
- A new library needs a good reason. Each one makes the installation larger and more fragile.
- Tests and examples hold made-up texts only. Never add texts, usernames or keys from real people.

## What the project says no to

| No to | Because |
|:---|:---|
| Reading a site that does not allow it, logging in, pretending to be a browser or going around a wall | The app only reads what the sites have opened to programs |
| Finding out who somebody is, or comparing usernames between sites | Nobody wrote in order to be identified |
| Training models on the texts | The sites have not agreed to it |
| Running language models on the user's own computer | The project is built for models through external services. Only the small models that compare sentences run locally. |
| Numbers or claims without a source in the material | The report must be possible to check |

## Make a release

For those who can merge to `main`:

1. Change the number in `src/fpf/__init__.py`.
2. Describe what is new under a heading with the same number at the top of [CHANGELOG.md](CHANGELOG.md).
3. Merge. GitHub then tests the version, publishes it with the text from the changelog, and tries the installation in the README on Windows, macOS and Linux. Follow it under [Actions](https://github.com/MelkerHaggander/forum-problem-finder/actions/workflows/release.yml).

What you contribute is published under the project's [MIT licence](LICENSE).
