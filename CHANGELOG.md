# Changelog

What is new in each version, newest first.

## 1.3.0 (2026-12-28)

The app has a new name. It was called Reddit Problem Finder, but it reads many forums and works without Reddit.

**If you have the old version:** close it with Ctrl+C. An analysis that is not finished can go on in the new version. Then run these three commands, one at a time:

```bash
uv tool uninstall reddit-problem-finder
```

```bash
uv tool install --python 3.13 "forum-problem-finder @ https://github.com/MelkerHaggander/forum-problem-finder/releases/latest/download/forum-problem-finder.zip"
```

```bash
fpf
```

Your analyses, settings and saved keys follow along at the first start.

**New**

- The command is `fpf` instead of `rpf`. Environment variables begin with `FPF_`. Those that begin with `RPF_` still count.
- A logo of its own, in the app, the browser tab and the PDF report.
- The page for a running analysis shows finished steps clearly: figures beside the name of the step, longer text under it, and the chosen forums grouped by site.
- `fpf import --forum` limits an import to forums of any kind. `--sub` still works.
- The example and the page for your own files no longer look as if every forum were on Reddit.
- Releases. The app is now installed from the latest release and updated with one command.

**Fixed**

- A long result squeezed the name of its step into one letter per line.
- The plan could be written in English although the report was to be in Swedish.
- Text could be seen through the bars at the top and bottom of the page.

## 1.2.0 (2026-12-27)

The app reads open forums by itself and no longer needs Reddit, which is closing its interface. [Pull request 3](https://github.com/MelkerHaggander/forum-problem-finder/pull/3) has the details.

**New**

- Four sources without a key: Hacker News, 88 communities on Lemmy, 44 independent forums on Discourse, and error reports on GitHub. The app picks the forums that fit the question, and you can switch off sources or name forums of your own.
- Before a forum is read, the app reads its `robots.txt` and terms. If they say no or cannot be understood, the forum is left alone and the report says so.
- The number of people is adjusted between large and small sites, so that a large site does not decide what is common.
- The report tells which sites the texts come from and what they may be used for.

**Fixed**

- The column *People per 100 read* counted texts. It now counts people.

## 1.1.0 (2026-12-25)

A new design for the app and the report. The results themselves are not changed. [Pull request 2](https://github.com/MelkerHaggander/forum-problem-finder/pull/2) has the details.

**New**

- Every dot is a person and every capsule a discussion. A stronger colour means harder hit.
- The start page is a sentence with blanks instead of a form.
- More tables and charts in the report: what people lose, how hard they are hit, where it is written, the share over time and how the score was calculated.
- Light and dark mode.

## 1.0.0 (2026-12-25)

The first complete version. It replaces an earlier set of commands with a tool that is used in the browser. [Pull request 1](https://github.com/MelkerHaggander/forum-problem-finder/pull/1) has the details.

- Finds problems in an area, or investigates one problem and judges the evidence for and against it.
- Nine steps that can be followed, stopped and resumed without paying twice for finished work.
- Shows the expected cost before the start. The budget is a hard limit.
- Counts people, not texts. Every quote is compared with its source, and every claim is checked by a second model.
- Report in the browser and as PDF, Markdown and JSON, in English and Swedish.
