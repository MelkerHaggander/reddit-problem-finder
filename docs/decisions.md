# Decisions

The twelve questions the project had to answer, what was chosen, and why. Prices, terms and access rules were looked up on 2026-12-24, those of the forums on 2026-12-25 and 2026-12-26. They change over time. Measured numbers are in [results](results.md).

**Read this first:** no paid call was allowed during development and no API key was available. The choice of language models therefore rests on price, terms and published indexes, not on own measurements. `fpf benchmark` measures any model on labelled texts with your own key. The tool was also built by an AI assistant from Anthropic, so weigh the default provider with that in mind.

## 1. Which language models?

Two roles, since the needs differ. *Bulk* reads thousands of texts and checks claims. *Strong* makes the plan, joins groups and writes the deep analysis in 10 to 20 calls.

| Provider | Bulk | Strong | USD per million tokens, bulk in/out and strong in/out |
|:---|:---|:---|:---|
| **Anthropic (default)** | Claude Haiku 5.5 | Claude Opus 5.6 | 0.10/0.50 and 4.00/20.00 |
| OpenAI | GPT-6 Luna | GPT-6.1 Terra | 0.10/0.50 and 1.00/5.00 |
| Groq | gpt-oss 20B | gpt-oss 120B | 0.17/0.36 and 0.33/0.71, free tier with low limits |
| OVHcloud (EU) | gpt-oss 120B | DeepSeek V4.1 Flash | 0.09/0.47 and 0.31/1.25 |
| Google | Gemini 3.5 Flash-Lite | Gemini 3.8 Flash | 0.30/2.50 and 1.50/7.50 |
| OpenRouter | GPT-6 Luna | GPT-6.1 Terra | 0.10/0.50 and 1.00/5.00 |

Reasons for the default:

- The bulk model costs the same as GPT-6 Luna and ranks higher in the Artificial Analysis Intelligence Index v5: about 37 against 28. gpt-oss 120B is slightly cheaper but gets 4. The figures were read from copies at [Benchmark Almanac](https://www.benchmarkalmanac.com/benchmarks/artificial-analysis-intelligence-index/) and [atlas.village.dev](https://atlas.village.dev/benchmarks/aa-intelligence-index-v5-0). The index is general and does not test problem detection.
- The terms say that content from API customers is not used for training.
- The strong steps decide what the report says, and are few. That is where a better model pays off.
- One key covers both roles.

The main alternative is OpenAI, at about a third of the cost. Claude Sonnet 5.6 as strong model halves the cost of the strong steps. Claude Opus 5.6 requires that Anthropic may keep data for 30 days. If the safety filter of Opus or Sonnet refuses a text, the request falls back to another Claude model. That is switched on.

## 2. Which provider?

The ones above, chosen in the settings. Any other address that speaks the OpenAI format works too, so nobody is locked in. Each provider is shown with its terms for data and training and must be accepted before the first text is sent. New accounts often have low limits. The tool then waits and sends fewer calls at a time instead of stopping.

| Asked | Answer |
|:---|:---|
| Free start | Groq has a free tier, but its daily limits stretch a normal analysis over several days. Expect lower quality. |
| Free tier to avoid | Gemini's free tier uses the content to improve Google's products |
| Not built in | DeepSeek and Mistral directly, since their terms or model names could not be confirmed. Both can be typed in as an own address. |
| Local models | Refused, as the project requires external APIs |

## 3. Which architecture?

One local Python program with a web interface, SQLite and a pipeline of nine resumable steps. See [architecture](architecture.md).

| Choice | Instead of | Reason |
|:---|:---|:---|
| FastAPI, server-made pages, plain JavaScript | React or Streamlit | No build step, one install command, full control of progress and access |
| SQLite | Postgres, DuckDB, Parquet files | Nothing to install, safe against crashes, easy to delete |
| Compressed sentence models run directly with ONNX Runtime | PyTorch, fastembed | No PyTorch to install. Three times as fast as the uncompressed models in fastembed on 4 cores, with about the same quality. A vector does not depend on which texts are handled at the same time, so results can be repeated. |
| Own small step runner | LangChain, Celery | Budget, resume and cache are the core of the tool and need full control |
| fpdf2 | A browser or LaTeX for PDF | Pure Python, embeds the fonts |

## 4. Where do the texts come from?

From forums that have opened an interface for programs. The first versions relied on Reddit, but Reddit closed new API access in 2026 and closes the rest in March 2027 according to the sources in [Reddit](own-files.md#reddit). Version 1.2 therefore works without it.

The sources were weighed in this order: may the texts be fetched and analysed, do people describe problems of their own there, can the right discussions be found, and how many subjects are covered. Size came last. The rules, the numbers and what was left out are in [Sources](sources.md).

| Source | Decision | Reason |
|:---|:---|:---|
| Hacker News | Used | Everything can be searched, without a key and with generous limits |
| Independent forums on Discourse | Used, forum by forum | The clearest descriptions of problems within a subject. Each forum has its own rules, and 44 of the 268 that were looked at passed. |
| Lemmy | Used | The closest to Reddit in form and breadth. No key. |
| Issues on GitHub | Used | The clearest right to use the texts, but only about software and devices |
| Reddit's API | Kept for those with approved access | [PRAW](https://github.com/praw-dev/praw) 8 (BSD licence) is maintained and handles limits and login |
| Files of your own | Kept | The way in for every other forum and language |
| Stack Exchange | Left out | Its rules forbid collecting for AI tools without written consent |
| Scraping or unofficial endpoints | Rejected | Would go around the sites' access control |
| Automatic download from third-party archives of Reddit | Rejected | No licence was found. Their files can be imported if you have the right to use them. |

How it is built:

| Choice | Instead of | Reason |
|:---|:---|:---|
| A list of 132 forums chosen by hand and by measuring, from which the planning model picks | Finding forums automatically by how their names and texts resemble the question | Tried first, and gave weak picks. The list costs about 2,500 tokens in one call. |
| The forum's rules are read again every week | Trusting the list | Rules change, and you can name forums that are not in the list |
| When the rules are unclear, the forum is left alone | Asking you to decide | You would have to read and judge the terms of every forum |
| Searches where there is one, else lists of titles where the closest are opened | Fetching everything | Few calls, and no load on forums run by volunteers |
| On Hacker News, discussions are chosen by the comments that the search finds in them | Choosing by the headline alone | Says more about what people write there. [Measured](results.md#are-the-right-discussions-opened) on five questions. |
| One small class per source with the same functions | A common interface service | Each source can be switched on, off or changed without touching the others |
| The number of people is adjusted between large and small sites | Counting straight off | A large site would decide what is common. See [Method](method.md#large-and-small-sites). |
| People are counted on each site by itself | Comparing user names between sites | Could reveal who somebody is, and the same name can be two people |

## 5. How are problems found?

A free local score decides the reading order, a cheap model reads and labels, and a random sample of the unread texts measures what was missed. Nothing is thrown away for lacking problem words.

The first version threw away texts that did not both match an English word list and resemble 20 example sentences. Of 284 labelled texts it kept none. The word list alone found 5 % of the problems and 2 % of the indirect ones. That is why an order replaced the filter.

Compared: word signals alone, two small static models (potion) and two sentence models, each together with the words. The sentence models were clearly better in areas that were never used for fitting: 81 and 82 % right order in pairs (AUC) against 71 % for words alone and 73 to 74 % with the static models.

| Model used | For | Licence of the original | File |
|:---|:---|:---|:---|
| bge-small-en-v1.5 | English, also when both languages are allowed but only forums in English are read | MIT | [Conversion by Xenova](https://huggingface.co/Xenova/bge-small-en-v1.5), 35 MB |
| paraphrase-multilingual-MiniLM-L12-v2 | Other languages | Apache 2.0 | [Conversion by Xenova](https://huggingface.co/Xenova/paraphrase-multilingual-MiniLM-L12-v2), 135 MB |

The files are fixed to one version and checked against a checksum. The conversions carry no licence tag of their own. Their weights use 7 of 8 bits, the form that ONNX Runtime recommends for older processors. That was read from the files but not tried on an older processor.

## 6. How are problems grouped?

1. The model writes each mention as one plain English sentence, whatever the language and wording of the source.
2. Sentences with the same meaning are joined locally (bge-small, average linkage, cosine distance 0.225).
3. The strong model joins groups that are the same problem and gives each a definition. It is told to keep different causes apart.
4. The bulk model checks every mention against the definition of its problem and moves the ones that do not fit.

Tested against HDBSCAN, three other sentence models and TF-IDF on real customer questions with known groups (Banking77). The local step is set to split rather than merge, since step 3 can join groups but not split them.

## 7. How is severity measured?

From what people say they lose, not from their tone: 70 % loss, 22 % how lasting it is, 8 % frustration. What nobody mentions is shown as unknown. See [method](method.md). Compared with 30 examples judged beforehand, the formula follows the judgement closely (rank correlation 0.97), while tone alone goes the wrong way (-0.60). The formula was tuned on the same examples, and the AI assistant that built the tool judged them, so this shows that it does what was meant, not that it is right in general.

## 8. How are problems ranked?

A weighted sum of frequency, severity, consequences and spread, times a factor for thin evidence. The purpose changes the weights. All parts are shown next to every problem. Problems under the minimum number of people get no rank.

## 9. How is the cost kept low?

| Measure | Effect |
|:---|:---|
| Only the best texts are read, 20 per call | The cost depends on the chosen depth, not on the size of the material |
| Cheap model for reading and checking, strong model for 10 to 20 calls | Most tokens cost a fortieth |
| Reading stops when almost nothing new turns up | Less is spent on material with few problems |
| Answers are stored | A second run of the same analysis is free |
| Hard budget | Reserved before every call, so it cannot be passed |

Costs per size and depth are in [results](results.md).

## 10. How is large material handled?

Streaming import, reading in pages, copies only of the texts that are read, and grouping in parts. At standard depth the highest memory use is 300 MB for 100,000 texts and 344 MB for 1,000,000. See [results](results.md).

## 11. How is quality assured?

Every quote is looked up in its source, every mention is checked against its problem, and every claim is checked against its quotes by a second model. Numbers without a source remove the claim. Counts, order and references are recomputed before the report is written, and the result of each check is printed in the report. See [method](method.md).

## 12. What happened to the first version?

| Part | Decision | Reason |
|:---|:---|:---|
| Reddit as the only source | Replaced in 1.2 | Reddit closes its open API |
| Streaming of compressed archives | Kept, extended | Worked well. Now also JSON, CSV and Reddit's own export. |
| One-way codes for usernames | Kept | Good protection of privacy |
| Budget guard | Improved | Now reserves before the call and holds for parallel calls |
| Retry rules, reading of JSON answers | Improved | Same idea, now with schemas and validation |
| Word list as filter | Replaced | Found 5 % of the problems in the test |
| 20 example sentences as filter | Replaced | Found 2 % of the problems. Little better than chance as an order (AUC 0.54). |
| Severity from tone and upvotes | Replaced | Measured anger, not consequences |
| Frequency from posts | Replaced | Ten posts by one person counted as ten |
| UMAP and HDBSCAN | Replaced | 23 % of the texts ended up without a group |
| Polars and Parquet files, all in memory | Replaced by SQLite | Memory and resume |
| PyTorch | Removed | 2.7 GB to download on Linux and 0.13 GB on Windows and macOS (version 2.16). ONNX Runtime does the same work here. |
| Config files for every industry | Removed | The user should only have to describe the question |
| Markdown report | Replaced | Had no links to sources and no uncertainty. Now also PDF and JSON. |

The old code is in the git history at `500a520`.

## Design

New in version 1.1. The aim was the way Apple designs: large type, much space, few things at a time, and one idea that carries the rest. Here the idea is that **every dot is a person**. All results rest on counting people, so the reader sees the people and not a symbol for them. [Method](method.md#the-dots) explains how the dots are made.

| Choice | Instead of | Reason |
|:---|:---|:---|
| A dot for each person, a capsule for each discussion, a stronger colour for those who are hit harder | Meters and bars for a score | Shows how many, how spread and how serious in one look. It also shows what a number hides, such as five people in a single discussion. |
| The start page is a sentence with blanks | A form with a row of fields | It reads like the question it becomes, and few blanks must be filled in |
| Tables for what the reader compares, charts for the share of texts per month and for the way from texts to problems | A chart for everything | The values can be read. A chart is used where the shape says more than the numbers. |
| The quote stands next to the claim, with the same number | Quotes in an appendix | The source can be checked while reading |
| Three steps of one colour, from light to dark | A colour for each level | The steps can be told apart without colour vision, and the levels are also written out as words |
| Orange only for people, blue only for what can be pressed | Colour as decoration | A colour always means the same thing |
| One typeface in the pages and the PDF: Instrument Sans | The typeface of each computer | The report looks the same everywhere. The licence (OFL) allows it to be shipped with the tool. |
| The PDF is drawn from the same content as the page | The browser's own print | Page numbers, no heading alone at the bottom of a page, and the demo mark on every page |
