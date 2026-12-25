# Reddit Problem Finder

[![Tests](https://github.com/MelkerHaggander/reddit-problem-finder/actions/workflows/tests.yml/badge.svg)](https://github.com/MelkerHaggander/reddit-problem-finder/actions/workflows/tests.yml)

[Läs på svenska](README.sv.md)

Describe what you want to know. The tool reads Reddit discussions, finds the problems people describe, counts how many people have them, judges how serious they are, and writes a report where every claim has a source.

It is free, open source and runs on your own computer. You pay only for the AI model you connect, and you set the limit.

![The overview in a report: ten ranked problems with a row of dots under each](docs/images/report.png)

*The overview in the report, here from the demo. Its texts are made up. Every dot is a person and every capsule a discussion. The darker the dot, the harder that person is hit.*

| You ask | You get |
|---|---|
| **Find problems.** "The ten most common and serious administrative problems among nurses in the past year." | A ranked list with evidence, causes, consequences and existing solutions |
| **Investigate one problem.** "Nurses have to document the same information twice." | A verdict: supported, mixed, spoken against, or not enough evidence |

It also finds problems that people do not call problems, such as "stayed an hour late again to finish the charting".

## Before you start: the material

**The tool does not download anything from Reddit on its own.** Reddit has closed its open API for new users, and what remains closes in March 2027. You either import files that you have the right to use, or connect your own approved API access. See [Getting Reddit material](docs/reddit-access.md).

You can try everything without material, key or cost: the demo uses made-up texts.

## Install

You need Windows, macOS or Linux, about 1 GB of disk space and 4 GB of memory. First install [uv](https://docs.astral.sh/uv/), which also fetches Python if you lack it.

Windows, in PowerShell:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

macOS and Linux:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Open a new terminal window and install the tool:

```bash
uv tool install --python 3.13 "reddit-problem-finder @ https://github.com/MelkerHaggander/reddit-problem-finder/archive/refs/heads/main.zip"
```

Start it. Your browser opens.

```bash
rpf
```

Update later:

```bash
uv tool upgrade --reinstall reddit-problem-finder
```

uv can answer *Nothing to upgrade* even when it has fetched newer code.

Without uv: Python 3.11 to 3.14 (at most 3.13 on a Mac with an Intel processor), a virtual environment, and `pip install` with the same text in quotation marks.

## First analysis

![The start page: a sentence with blanks to fill in, and the expected cost next to the start button](docs/images/start.png)

1. **Try the demo.** It shows the whole flow in a few seconds.
2. **Add a key** on the page *Settings*. The recommended provider is Anthropic. The key is saved in your computer's key store.
3. **Import material** on the page *Material*. JSON, JSON Lines and CSV work, also packed as `.zst` or `.gz`.
4. **Describe your question.** Only the question and the period are needed. The expected cost is shown before you start.
5. **Follow the progress.** You can stop and resume at any time without paying twice.
6. **Read the report** in the browser, or download it as PDF, Markdown or JSON.

With Anthropic you can sign in instead of making a key. Run this once, then tick *Use my sign-in* in the settings:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

The first real analysis downloads a small model that compares sentences (35 MB, and 135 MB more for other languages than English). It runs on your computer and does not write any text.

## Cost

The tool, its database and running it cost nothing. You pay your AI provider for each analysis. Expected cost in USD, with ten problems analysed in depth:

| Depth | Texts read | Anthropic, find problems | Anthropic, one problem | OpenAI, find problems | OpenAI, one problem |
|---|---|---|---|---|---|
| Quick | 400 | 1.14 | 0.34 | 0.32 | 0.11 |
| Standard | 2,000 | 1.52 | 0.71 | 0.51 | 0.30 |
| Thorough | 8,000 | 2.94 | 2.13 | 1.22 | 1.01 |

These are estimates from list prices on 2026-12-24, with a guess for the hidden reasoning that providers bill. Expect between 0.6 and 1.8 times as much. The size of your material does not matter, only the depth. **The budget you set (2 USD from the start) is a hard limit:** the analysis pauses before it is passed. If the budget is too low for the chosen depth, the tool reads fewer texts and says so. Groq has a free tier, but its daily limits stretch a standard analysis over about five days. More in [Results](docs/results.md).

## What to know about the results

- Reddit users are not a sample of the population, and unhappy people write more. The report counts people in the material. It never says how common a problem is in general.
- The model reads the most promising texts, not all. A random sample of the rest shows how much may have been missed.
- Every quote is checked word for word against its source, and every claim is checked by a second model. That lowers the risk of errors but does not remove it. Follow the links before you act on something important.
- The test texts behind the [results](docs/results.md) are made up and labelled by the AI assistant that built the tool. No independent person has checked them.
- The AI models have not been measured by the developer, since no paid calls were allowed. Run `rpf benchmark` to measure yours on labelled texts, for about 0.35 USD.
- The connection to Reddit's API is only tested against a simulated server.

## From the terminal

| Command | Does |
|---|---|
| `rpf` | Starts the app in the browser |
| `rpf import FILES` | Imports material |
| `rpf analyze --area "Nursing" --audience "Nurses"` | Finds problems and saves the report in the current folder |
| `rpf analyze --problem "Nurses document the same thing twice"` | Investigates one problem |
| `rpf analyze --demo` | Runs the demo and saves its report |
| `rpf benchmark` | Measures your models |
| `rpf doctor` | Checks keys, folders and models |

`rpf COMMAND --help` shows all options.

## Documentation

| Page | About |
|---|---|
| [Getting Reddit material](docs/reddit-access.md) | Rules, file formats, own API access, privacy |
| [Example report](docs/example-report.md) | From the demo. The texts in it are made up. |
| [Method](docs/method.md) | How texts are chosen, and how frequency, severity and rank are calculated |
| [Results](docs/results.md) | Measured quality, speed, memory and cost |
| [Decisions](docs/decisions.md) | Models, providers and methods, with reasons and alternatives |
| [Architecture](docs/architecture.md) | Parts, storage, resume, security, how to extend |

## Development

```bash
git clone https://github.com/MelkerHaggander/reddit-problem-finder
```

```bash
uv venv && uv pip install -e ".[dev]"
```

```bash
uv run --no-sync pytest
```

The tests need no internet and no key, and never call a paid API.

## Licence

[MIT](LICENSE). The fonts have their own free licences, which lie beside them. The libraries have theirs, among them fpdf2 with LGPL 3.0.
