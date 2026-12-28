# Architecture

One Python program on your own computer. No server, no account, no build step. Two kinds of calls leave the computer: to the forums, to fetch texts, and to the language model, with the texts it is to read.

```
browser ── web (FastAPI, only 127.0.0.1) ─┐
terminal ── cli (Typer) ──────────────────┴─ engine ── pipeline (nine steps) ── report
                                               │          │             │
                                            app.db     sources       gateway
                                                       │     │          │
                                                 forums   data sets   provider API
```

## Parts

| Folder in `src/fpf` | Does |
|:---|:---|
| `web/`, `cli.py` | Pages, forms, progress, downloads. Same functions from the terminal. |
| `engine.py`, `importer.py` | Run one analysis and one import at a time in the background. Stop, resume, delete. |
| `pipeline/` | The steps, their prompts, the cost estimate |
| `llm/` | Provider list with prices and terms, adapters, and the gateway that every call passes |
| `sources/` | The forums, file import and the demo. One file for each kind of forum, all with the same functions (`reader.py`). `places.py` knows the forums, `permission.py` reads their rules, `web.py` makes the calls and `forums.py` chooses and fetches. |
| `text/`, `embed.py` | Cleaning, privacy, language, problem signals, local sentence vectors |
| `report/` | Collects the verified data once, then writes page, PDF, Markdown and JSON from it. `words.py` holds the wording and `figures.py` the values behind the pictures, for all formats. |
| `resources/` | Lists of sources, forums and AI providers, texts in Swedish and English, word signals, labelled examples, fonts |

## The steps

| Step | Model | Result |
|:---|:---|:---|
| 1 Plan | strong | Interpretation, wordings, search terms, forums, purpose |
| 2 Forums | local | Chosen forums with reason, closeness to the topic, share of own experience |
| 3 Collect | local | Discussions and answers from the chosen forums, and what they cover month by month |
| 4 Filter | local | Noise left out, a first score for every text |
| 5 Detect | local, then bulk | Label per text, mentions with quote, cause, consequence, severity |
| 6 Group | local, then strong, then bulk | Problems with a definition, every mention checked against it |
| 7 Rank | none | People, discussions, severity, change over time, score |
| 8 Deep analysis | strong, then bulk | Claims with sources, checked by the second model |
| 9 Report | none | Checks and one JSON file that all formats are made from |

*Bulk* is a cheap model that reads many texts. *Strong* is a better model for the few steps that need judgement. Both are chosen in the settings.

## Storage

Everything is in one folder that only your user account can open: `~/.local/share/forum-problem-finder` on Linux, `~/Library/Application Support/ForumProblemFinder` on macOS, `%LOCALAPPDATA%\ForumProblemFinder` on Windows. `FPF_HOME` moves it.

Until version 1.3.0 the app was called Reddit Problem Finder. The first start after that gives the old folder the new name, and saved API keys follow when they are used. Variables that begin with `RPF_` still count.

| File | Holds |
|:---|:---|
| `app.db` | Settings, list of analyses and data sets, model answers for reuse, use and cost |
| `datasets/<id>.db` | Imported texts, one file per import. Fetched texts, one file per analysis, deleted after 2 days. |
| `runs/<id>/run.db` | State of one analysis: steps, scores, mentions, problems |
| `runs/<id>/report.json` | The finished report |
| `secrets/` | The salt for writer codes, and API keys if the computer has no key store |
| `models/` | The two sentence models |

SQLite was chosen since it needs no installation, handles millions of rows, and makes deletion simple: one import or one analysis is one file. `secure_delete` overwrites removed rows. When an analysis is done, only texts with a mention are kept in it.

## Fetching

- Sites are read side by side, at most eight at once, each at its own pace: a second between calls, half a second at Hacker News, 2 to 6 seconds between searches at GitHub.
- A call that fails is tried four times. If a site asks for a pause of up to two minutes it is given one. After that the site is left for this time and the others go on.
- Every finished call is saved. A resumed analysis goes on with the next one.
- Only encrypted addresses on the open web are called, also after a redirect. An answer over 30 MB is refused.
- The rules of a forum are read before its texts, and again after a week. See [Sources](sources.md#how-a-forum-is-asked).

## Large material

- Files are read as a stream and written in batches. Compressed archives are never unpacked to disk.
- Texts are read from the database 5,000 at a time. A text is copied into the analysis only when a model is to read it.
- The word score runs on every text, the slower comparison by meaning only on the four best for each text that can be read.
- Clustering compares at most 5,000 statements at a time, since its memory grows with the square of the number.
- Calls to the model run side by side, 4 by default.

## Stop and resume

- A finished step is never done again. A step that was stopped goes on where it was.
- Every model answer is stored under a hash of model, prompt and schema. The same question is never paid for twice, also not in a new analysis.
- The app can be closed or crash at any time. The analysis is then marked as interrupted and continues when you press resume.
- A stopped analysis shows what it has so far, marked as incomplete on every page.

## The gateway

Every call to a model passes `llm/gateway.py`, in this order:

1. Kill switch (`FPF_KILL_SWITCH=1` stops all calls)
2. Stored answer
3. Size of the prompt against the model's limit
4. Limits per minute and day
5. **Budget.** The highest possible cost of the call is reserved before it is sent and replaced by the real cost after. If it does not fit, the analysis pauses. The limit therefore holds also when calls run side by side.
6. The call, with up to 5 attempts and growing pauses for temporary errors. If the provider says how long to wait, that is used, and one call at a time goes on trying while the others wait in line.
7. Validation against the schema and against the material. An invalid answer gets one new chance, and a cut-off answer one with twice the room. After that the text is skipped or the claim is left out, never guessed.

The adapters speak two formats: Anthropic's own SDK, and the OpenAI format over HTTPS that most providers offer. Addresses on your own computer or network are refused, since language models shall not run locally.

## Security and privacy

| Risk | Protection |
|:---|:---|
| Other programs or web pages reach the app | It listens only on 127.0.0.1, needs a secret link once per browser, checks host and origin, and has a strict content policy |
| Keys leak | Kept in the system's key store, or in a file only you can read. Never shown again, never in the database, logs or reports. |
| Texts contain instructions to the model | Texts are sent as marked data. The model has no tools and its answer is only accepted as data in a fixed form. |
| Texts contain code | Everything from outside is escaped in HTML, Markdown and PDF |
| People can be identified | Usernames become a one-way code before storage, a different one for each site. Usernames, mail addresses and phone numbers are removed before a text is sent. |
| Too much is sent | Only texts chosen for reading are sent, at most 4,000 characters each. The first time a provider is used you must accept it. |

## Change or extend

| You want to | Do this |
|:---|:---|
| Use another model or provider | Choose it in the settings, or type any address that speaks the OpenAI format |
| Update prices | Edit `resources/models.yaml`. The date in `checked` is shown to the user. |
| Change weights or thresholds | Constants at the top of `pipeline/rank.py`, `detect.py` and `group.py` |
| Add a forum | A few lines in `resources/sources.yaml` |
| Add a kind of source | Write a class with the functions in `sources/reader.py`, `lemmy.py` is a short example. Add its name in `places.py`, `forums.py`, `models.py` and `resources/sources.yaml`. |
| Change the look | Colours and sizes stand at the top of `web/static/app.css` for the pages and of `report/layout.py` for the PDF |
| Add a language in the interface | Add a column in `resources/ui.yaml` and `text.yaml`, and its code to `LANGS` in `i18n.py` |

Tests: `pytest` runs everything without internet or keys. The scripts in `benchmarks/` measure speed, memory and quality. See [results](results.md).
