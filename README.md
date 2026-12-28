<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/banner-dark.svg">
    <img alt="Forum Problem Finder" src="docs/brand/banner-light.svg" width="100%">
  </picture>
</p>

[![Tests](https://img.shields.io/github/actions/workflow/status/MelkerHaggander/forum-problem-finder/tests.yml?branch=main&label=tests)](https://github.com/MelkerHaggander/forum-problem-finder/actions/workflows/tests.yml)
[![Latest release](https://img.shields.io/github/v/release/MelkerHaggander/forum-problem-finder?label=release)](https://github.com/MelkerHaggander/forum-problem-finder/releases/latest)
[![Python 3.11 to 3.14](https://img.shields.io/badge/python-3.11_to_3.14-blue)](#install-it-yourself)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue)](LICENSE)

Forum Problem Finder reads discussions in online forums and finds the problems people describe. It counts how many people have each problem, judges how hard they are hit, and writes a report where every claim links to its source.

It picks the forums itself, from Hacker News, Lemmy, GitHub and 44 independent forums, or reads files of your own. It is free and open source and runs on your computer. You connect an AI service with your own key and decide what an analysis may cost.

[Install](#install), then follow the guide to [your first analysis](#your-first-analysis). [Läs på svenska](README.sv.md).

<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/report-dark.png">
    <img alt="The overview in a report: ranked problems, each with a row of dots, number of people, severity and evidence" src="docs/images/report.png">
  </picture>
</p>

*The overview in a report, here from the built-in example. Its texts are made up. Every dot is a person, and every capsule is a discussion.*

## What you can ask

| You ask | You get |
|:---|:---|
| **Find problems.** "The ten most common and serious administrative problems among nurses in the past year." | A ranked list with evidence, causes, consequences and existing solutions |
| **Investigate one problem.** "Nurses have to document the same information twice." | A verdict: supported, mixed, spoken against, or not enough evidence |

It also finds problems that nobody calls a problem, such as "stayed an hour late again to finish the charting".

## Install

You need Windows, macOS or Linux, about 1 GB of free disk space and 4 GB of memory. You do not need administrator rights, and Python is fetched for you if you lack it.

Choose one of two ways. Both give the same result.

### Let an AI assistant install it

This is the easiest way if you already use an assistant that can run commands on your computer, such as Claude Code, Codex, Cursor or GitHub Copilot. An ordinary AI chat works too. It then tells you what to type, one command at a time.

1. Open the assistant on your own computer. Any folder will do.
2. Copy the prompt below with the button in the corner of the box. Paste it and send it.
3. The assistant looks at your computer, tells you what it will install and waits for your yes. Everything that it installs is listed under [Install it yourself](#install-it-yourself). If it wants to install or change something else, ask why first.
4. When the app is open in your browser, go on with [your first analysis](#your-first-analysis).

Never paste an API key into the chat with the assistant. You type it in the app.

```text
Install Forum Problem Finder on my computer and start it, so that it opens in my browser.

About the app
It is free and open source and runs on my own computer. Its only official address is
https://github.com/MelkerHaggander/forum-problem-finder
It needs Windows, macOS or Linux, about 1 GB of free disk space and 4 GB of memory. It does not
need administrator rights.

How to work
- Answer in the language I write in, with plain words. I may be new to this.
- First find out what you need to know about my computer, without changing anything. Then tell me
  in a few lines what you will install and where, and wait for my yes.
- Use the commands below as they are written. Packages with similar names on PyPI and npm are
  other programs.
- If you cannot run commands on my own computer, for example because you run in the cloud, tell me
  how to open a terminal. Then give me one command at a time and wait for what it answered.
- If something fails, show me the error and explain it before you try anything else. Do not use
  administrator rights, switch off security settings or delete files to get around it.
- Never ask me for an API key or a password, and do not open files that hold them. I type my key
  into the app myself.
- Do not start an analysis for me, since it costs money. The built-in example is free.

Steps
1. Find out the system, the free disk space and whether uv is installed: uv --version
2. If uv is missing, install it with its official installer.
   Windows, in PowerShell:
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   macOS and Linux:
   curl -LsSf https://astral.sh/uv/install.sh | sh
3. Install the app:
   uv tool install --python 3.13 "forum-problem-finder @ https://github.com/MelkerHaggander/forum-problem-finder/releases/latest/download/forum-problem-finder.zip"
4. Check it. fpf --version answers with a number. fpf doctor goes through the installation. It ends
   with an error code because the API key is missing. That is expected at this point.
5. Start it with fpf, in a terminal window of its own or in another way that keeps it running when
   you are done. It opens my browser at an address that begins with http://127.0.0.1. If no browser
   opens, give me the address.

Good to know
- A terminal that was open before step 2 does not find uv or fpf. Open a new one, or use the full
  path: %USERPROFILE%\.local\bin on Windows, ~/.local/bin on macOS and Linux. If a new terminal
  does not find them either, run uv tool update-shell and open another one.
- If fpf starts some other program, use forum-problem-finder instead. It is the same command.

When it runs, tell me
- that "Show an example" on the start page shows a finished report, without a key and at no cost,
- that an analysis of my own needs a key from an AI service, that I add it on the page Settings,
  and that the app shows the expected cost before I start,
- how I start the app again (fpf), close it (Ctrl+C in its window), update it
  (uv tool upgrade forum-problem-finder) and remove it (uv tool uninstall forum-problem-finder).

You are done when the start page is open in my browser. If you cannot get that far, tell me where
it stopped and what I can do.
```

### Install it yourself

**1. Install [uv](https://docs.astral.sh/uv/).** It fetches the app, keeps it apart from other programs and updates it.

On Windows, open PowerShell from the start menu and run:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

On macOS or Linux, open the terminal and run:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**2. Open a new terminal window** and install the app. The old window does not find uv.

```bash
uv tool install --python 3.13 "forum-problem-finder @ https://github.com/MelkerHaggander/forum-problem-finder/releases/latest/download/forum-problem-finder.zip"
```

**3. Start it.** Your browser opens. Leave the terminal window open while you use the app, and close the app with Ctrl+C.

```bash
fpf
```

Next time you only need the last command.

### Update or remove it

Close the app first. This fetches the latest version. The [changelog](CHANGELOG.md) tells what is new.

```bash
uv tool upgrade forum-problem-finder
```

This removes the app. Your analyses, settings and keys are kept, in case you install it again.

```bash
uv tool uninstall forum-problem-finder
```

## Your first analysis

<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/start-dark.png">
    <img alt="The start page: a sentence with blanks to fill in, and the expected cost next to the start button" src="docs/images/start.png">
  </picture>
</p>

1. **Look at the example.** Press *Show an example* on the start page. It takes a few seconds, needs no key and costs nothing.
2. **Connect an AI service.** Open *Settings*, choose a service and follow the link to create a key there. Paste the key in the app, not in a chat, and press *Save and test the key*. The test costs nothing. Anthropic is the default. OpenAI costs about a third as much. Groq has a free tier, but its daily limits stretch a standard analysis over about five days.
3. **Write your question.** Choose *Find problems* if you know the field but not its problems. Choose *Investigate a problem* if you have one in mind and want to know whether others have it too.
4. **Check the cost and start.** The bar at the bottom shows the expected cost. The first time you also accept that selected texts are sent to the AI service. Then press *Start the analysis*.
5. **Let it work.** The page shows every step. Fetching the texts takes 1 to 12 minutes, and the AI service needs time on top of that. You can close the tab, but not the terminal window. You can stop and go on later without paying twice.
6. **Read the report** in the browser, or download it as PDF, Markdown or JSON. You find it again under *Earlier analyses*.

### Questions that work well

- Name the audience. "Self-employed electricians" gives better forums than "companies".
- Write a problem the way you would tell it to a colleague, and take one at a time.
- Start with *Quick* under *More settings*, *Depth*. It costs the least and shows whether the forums talk about the subject at all.

### Two things to know the first time

With Anthropic you can sign in instead of making a key. Run this once, then switch on *Use my sign-in* in the settings:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

The first real analysis also downloads a small model that compares sentences (35 MB, and 135 MB more for other languages than English). It runs on your computer and does not write any text.

## How to read the report

<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/problem-dark.png">
    <img alt="One problem in a report: the people as dots, a table of how hard it hits them, and quotes with their sources" src="docs/images/problem.png">
  </picture>
</p>

| In the report | Means |
|:---|:---|
| A dot | One person who describes the problem. The colour shows how hard that person is hit. |
| A capsule | One discussion. Many capsules mean that the problem comes up in many places. |
| A small number after a sentence | The quote that the sentence rests on. The source under the quote opens the discussion. |
| Severity | 0 to 100, from what people say that they lose in time, money, productivity or health, and how lasting it is. An angry tone alone gives a low value. |
| Evidence | Weak, moderate or strong, from how many people and discussions there are. *Strong* means at least 10 people in 5 discussions. |
| Score | Frequency, severity, consequences and spread together. It decides the order. |

The AI models read and word things. All numbers are plain arithmetic, described in [Method](docs/method.md).

## What it costs

The app itself costs nothing. You pay your AI service for each analysis. Expected cost in USD, with ten problems analysed in depth:

| Depth | Texts read | Anthropic, find problems | Anthropic, one problem | OpenAI, find problems | OpenAI, one problem |
|:---|---:|---:|---:|---:|---:|
| Quick | 400 | 1.14 | 0.34 | 0.32 | 0.11 |
| Standard | 2,000 | 1.52 | 0.71 | 0.51 | 0.30 |
| Thorough | 8,000 | 2.94 | 2.13 | 1.22 | 1.01 |

These are estimates from list prices on 2026-12-24, with a guess for the hidden reasoning that providers bill. Expect between 0.6 and 1.8 times as much.

**The budget is a hard limit.** It is 2 USD from the start, and you can change it. The analysis pauses before the limit is passed. If the budget is too low for the chosen depth, the app reads fewer texts and says so.

## What the results can and cannot tell

- People who write in forums are not a sample of the population, and unhappy people write more. The report counts people in the material. It never says how common a problem is in general.
- Some subjects are thin in these forums, such as work in healthcare. The report then says that the evidence is weak.
- Texts from most of the forums may not be used in business without permission. Every report says what applies to its texts.
- The model reads the most promising texts, not all. A random sample of the rest shows how much may have been missed.
- Every quote is checked word for word against its source, and every claim is checked by a second model. That lowers the risk of errors but does not remove it. Follow the links before you act on something important.
- The test texts behind the [results](docs/results.md) are made up and labelled by the AI assistant that built the tool. No independent person has checked them.
- The AI models have not been measured by the developer, since no paid calls were allowed. Run `fpf benchmark` to measure yours on labelled texts, for about 0.35 USD.
- Hacker News, Lemmy and the independent forums are tested live. GitHub is mostly tested against a simulated server.

## Where the texts come from

The app chooses sources and forums from your question and fetches the discussions itself. This needs no account and no key.

| Source | Good for |
|:---|:---|
| Hacker News | Tech, work, companies, money, science |
| 44 independent forums | One subject each, such as cars, bookkeeping, smart homes or work at sea |
| Lemmy, 88 communities | Everyday life, jobs, money, health, hobbies and tech |
| GitHub | Error reports and requests about software and devices |
| Your own files | Any other forum. Works best in English and Swedish. |

It only uses interfaces that the sites have opened to programs, and asks each forum's rules first. The forums are in English and lean toward tech, hobbies and everyday life. You can switch off sources, name other forums, or [import your own files](docs/own-files.md). [Sources](docs/sources.md) tells how the forums were chosen, what they allow and what was left out.

## Your data

Analyses, imported files and settings stay in a folder on your computer that only your user account can open. *Settings* shows where it is. API keys are kept in the computer's key store.

| Goes to | What |
|:---|:---|
| The AI service | Your question and the texts chosen for reading, without usernames, mail addresses and phone numbers |
| The forums | Which lists and discussions to fetch. Hacker News and GitHub also get the search words. |

The app has no account of its own and sends no usage statistics.

## When something does not work

| What happens | Do this |
|:---|:---|
| `uv` or `fpf` is not recognised | Close the terminal window and open a new one. If that is not enough, run `uv tool update-shell` and open another one. |
| `fpf` starts some other program | Use `forum-problem-finder` instead. It is the same command. |
| No browser opens | Copy the address in the terminal window to your browser. |
| The analysis is paused | The page says why, such as a budget that is used up or a daily limit at the AI service. Change it and go on where it stopped. |
| The forums gave too little | Widen the subject or the period, name forums of your own under *More settings*, or import files. |
| Something else | Run `fpf doctor`. It checks folders, keys, models and sources, and costs nothing. |

Still stuck? [Ask in Discussions](https://github.com/MelkerHaggander/forum-problem-finder/discussions) or [report an error](https://github.com/MelkerHaggander/forum-problem-finder/issues/new/choose).

## From the terminal

Everything also works without the browser. `fpf COMMAND --help` shows all options.

| Command | Does |
|:---|:---|
| `fpf` | Starts the app in the browser |
| `fpf analyze --area "Nursing" --audience "Nurses"` | Finds problems and saves the report in the current folder |
| `fpf analyze --problem "Nurses document the same thing twice"` | Investigates one problem |
| `fpf analyze --area "Bookkeeping" --source discourse --forum forum.manager.io` | Reads only the independent forums, and this one for certain |
| `fpf import FILES` | Imports your own files, which `--data` then uses |
| `fpf analyze --demo` | Runs the example and saves its report |
| `fpf benchmark` | Measures your AI models |
| `fpf doctor` | Checks the installation |

## Documentation

| Page | About |
|:---|:---|
| [Example report](docs/example-report.md) | From the built-in example. The texts in it are made up. |
| [Sources](docs/sources.md) | The forums, their rules and limits, how they are chosen, what was left out |
| [Your own files](docs/own-files.md) | File formats, rights and privacy, and access to Reddit for those who already have it |
| [Method](docs/method.md) | How texts are chosen, and how frequency, severity and rank are calculated |
| [Results](docs/results.md) | Measured quality, speed, memory and cost |
| [Decisions](docs/decisions.md) | Models, providers and methods, with reasons and alternatives |
| [Architecture](docs/architecture.md) | Parts, storage, resume, security, how to extend |

## Contribute

Error reports, suggestions of forums and code are welcome. [Contributing](CONTRIBUTING.md) tells how to set up the project and what a good change looks like. Report security holes [in private](SECURITY.md).

## Licence

[MIT](LICENSE). The fonts have their own free licences, which lie beside them. The libraries have theirs, among them fpdf2 with LGPL 3.0.
