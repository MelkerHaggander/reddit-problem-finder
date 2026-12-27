# Reddit Problem Finder

[![Tests](https://github.com/MelkerHaggander/reddit-problem-finder/actions/workflows/tests.yml/badge.svg)](https://github.com/MelkerHaggander/reddit-problem-finder/actions/workflows/tests.yml)

[Läs på svenska](README.sv.md)

Describe what you want to know. The tool reads discussions in online forums, finds the problems people describe, counts how many people have them, judges how serious they are, and writes a report where every claim has a source.

It is free, open source and runs on your own computer. You pay only for the AI model you connect, and you set the limit.

![The overview in a report: ten ranked problems with a row of dots under each](docs/images/report.png)

*The overview in the report, here from the demo. Its texts are made up. Every dot is a person and every capsule a discussion. The darker the dot, the harder that person is hit.*

| You ask | You get |
|---|---|
| **Find problems.** "The ten most common and serious administrative problems among nurses in the past year." | A ranked list with evidence, causes, consequences and existing solutions |
| **Investigate one problem.** "Nurses have to document the same information twice." | A verdict: supported, mixed, spoken against, or not enough evidence |

It also finds problems that people do not call problems, such as "stayed an hour late again to finish the charting".

## Where the texts come from

The tool chooses sources and forums from your question and fetches the discussions itself. This needs no account and no key.

| Source | Good for |
|---|---|
| Hacker News | Tech, work, companies, money, science |
| 44 independent forums | One subject each, such as cars, bookkeeping, smart homes or work at sea |
| Lemmy, 88 communities | Everyday life, jobs, money, health, hobbies and tech. Built like Reddit. |
| GitHub | Error reports and requests about software and devices |

It only uses interfaces that the sites have opened to programs, and asks each forum's rules first. The forums are in English and lean toward tech, hobbies and everyday life. You can switch off sources, name other forums, or import your own files. [More about the sources](docs/sources.md).

**Reddit is not needed**, in spite of the tool's name. Reddit has closed its open API for new users, and what remains closes in March 2027. If you already have approved access, you can [connect it](docs/reddit-access.md).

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

1. **Try the demo.** It shows the whole flow in a few seconds. It needs no key, and its texts are made up.
2. **Add a key** on the page *Settings*. The recommended provider is Anthropic. The key is saved in your computer's key store.
3. **Describe your question.** Only the question and the period are needed. The expected cost is shown before you start.
4. **Follow the progress.** Fetching takes 1 to 12 minutes, depending on the depth. You can stop and resume at any time without paying twice.
5. **Read the report** in the browser, or download it as PDF, Markdown or JSON.

Do you have texts of your own? Import them on the page *Material*. JSON, JSON Lines and CSV work, also packed as `.zst` or `.gz`.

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

These are estimates from list prices on 2026-12-24, with a guess for the hidden reasoning that providers bill. Expect between 0.6 and 1.8 times as much. The number of texts fetched does not matter, only the depth. **The budget you set (2 USD from the start) is a hard limit:** the analysis pauses before it is passed. If the budget is too low for the chosen depth, the tool reads fewer texts and says so. Groq has a free tier, but its daily limits stretch a standard analysis over about five days. More in [Results](docs/results.md).

## What to know about the results

- People who write in forums are not a sample of the population, and unhappy people write more. The report counts people in the material. It never says how common a problem is in general.
- Some subjects are thin in these forums, such as work in healthcare. The report then says that the evidence is weak.
- Texts from most of the forums may not be used in business without permission. Every report says what applies to its texts.
- The model reads the most promising texts, not all. A random sample of the rest shows how much may have been missed.
- Every quote is checked word for word against its source, and every claim is checked by a second model. That lowers the risk of errors but does not remove it. Follow the links before you act on something important.
- The test texts behind the [results](docs/results.md) are made up and labelled by the AI assistant that built the tool. No independent person has checked them.
- The AI models have not been measured by the developer, since no paid calls were allowed. Run `rpf benchmark` to measure yours on labelled texts, for about 0.35 USD.
- Hacker News, Lemmy and the independent forums are tested live. GitHub is mostly tested against a simulated server, and Reddit only so.

## From the terminal

| Command | Does |
|---|---|
| `rpf` | Starts the app in the browser |
| `rpf analyze --area "Nursing" --audience "Nurses"` | Finds problems and saves the report in the current folder |
| `rpf analyze --problem "Nurses document the same thing twice"` | Investigates one problem |
| `rpf analyze --area "Bookkeeping" --source discourse --forum forum.manager.io` | Reads only the independent forums, and this one for certain |
| `rpf import FILES` | Imports your own material, which `--data` then uses |
| `rpf analyze --demo` | Runs the demo and saves its report |
| `rpf benchmark` | Measures your models |
| `rpf doctor` | Checks sources, keys, folders and models |

`rpf COMMAND --help` shows all options.

## Documentation

| Page | About |
|---|---|
| [Sources](docs/sources.md) | The forums, their rules and limits, how they are chosen, what was left out |
| [Reddit and your own files](docs/reddit-access.md) | File formats, own access to Reddit, privacy |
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
