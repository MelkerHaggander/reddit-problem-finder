# Results

Measured on 2026-12-25 with version 1.0.0. The scripts are in `benchmarks/`, and everything except the grouping test (needs a public file) can be repeated without internet, key or cost.

**What is not measured:** the AI models and real Reddit material. No paid call was allowed and no key was available. The numbers below are about the local parts and the program around the models. See [the end of the page](#not-measured).

All texts used for measuring order, long posts and severity are made up and labelled by the AI assistant that built the tool. **No independent person has checked the labels.** You can read and correct them in `src/rpf/resources/benchmark/` and `src/rpf/resources/demo/` and run the scripts again. There are 141 open and 48 blind texts in English and Swedish from eight areas, and 95 texts from the demo. They are few, so small differences mean nothing.

## Does the reading order find the problems?

284 texts, 165 with a problem, 101 of those indirect (no word such as "problem"). *Blind* are two areas that were never used for fitting.

| Method | AUC open | AUC blind | AUC indirect | Blind problems found when half of the texts are read |
|---|---|---|---|---|
| Words only | 0.86 | 0.71 | 0.64 | 62 % |
| Words + potion-base-8M | 0.89 | 0.73 | 0.67 | 62 % |
| Words + potion-multilingual | 0.90 | 0.74 | 0.71 | 62 % |
| **Words + bge-small, compressed (used for English)** | 0.91 | 0.81 | 0.74 | 65 % |
| **Words + MiniLM, compressed (used for other languages)** | 0.91 | 0.82 | 0.78 | 69 % |
| The same two, not compressed | 0.90 and 0.91 | 0.83 and 0.82 | 0.76 and 0.78 | 69 % and 69 % |

AUC is the chance that a text with a problem is ranked above one without. 0.5 is chance, 1.0 is perfect.

The first version of the tool filtered instead of ordering:

| Filter in the first version | Texts kept of 284 | Problems found | Indirect problems found |
|---|---|---|---|
| English word list | 15 | 5 % | 2 % |
| Likeness to 20 example sentences | 3 | 2 % | 2 % |
| Both, as it was used | 0 | 0 % | 0 % |

**When only the top is read**, in a harder test where one area is asked about (nursing) and the rest is noise. Share of the wanted texts found among the best 5, 10 and 20 %:

| Material | Words only | Words and meaning (used) |
|---|---|---|
| 284 short texts, any problem in nursing | 22, 37, 54 % | 22, 41, 65 % |
| 284 short texts, one given problem | 54, 62, 77 % | 54, 77, 77 % |
| 1,500 long posts, any problem | 30, 54, 75 % | 32, 50, 78 % |
| 500 long posts, all about nursing | 14, 20, 40 % | 14, 23, 38 % |

Meaning helps most with short texts and when one problem is looked for. In long posts it adds little. That is a weakness: the order there rests mostly on words.

## Is the problem still there when a long post is shortened?

One problem sentence hidden among other sentences. Share of posts where it is still in what is sent to the model:

| Length of the post | First version of this step: 1,800 characters | 4,000 characters, by words | 4,000 characters, by meaning (used) |
|---|---|---|---|
| 3,000 characters | 68 % | 100 % | 100 % |
| 6,000 characters | 35 % | 80 % | 83 % |
| 12,000 characters | 33 % | 57 % | 70 % |

## Are the same problems grouped together?

Local step only, on 10,003 real customer questions with 77 known topics ([Banking77](https://huggingface.co/datasets/PolyAI/banking77), CC BY 4.0), 8 samples. The strong AI model joins groups after this step, so splitting too much is better than joining too much.

| Method | Pairs that are right | Pairs found | F1 |
|---|---|---|---|
| **bge-small, threshold 0.225 (used)** | 76 % | 68 % | 0.72 |
| Threshold 0.20 | 83 % | 54 % | 0.65 |
| Threshold 0.25 | 63 % | 76 % | 0.68 |
| MiniLM, best threshold | 55 % | 55 % | 0.53 |

Earlier comparison on the smaller test part of the same data: HDBSCAN F1 0.65 with 23 % of the texts left without a group, all-MiniLM 0.56, potion-base-8M 0.47, TF-IDF with SVD 0.35.

## Does severity follow a judgement made beforehand?

30 made-up problems with 3 or 4 people each, judged from 1 (nuisance) to 5 (very serious) by the AI assistant that built the tool, before the formula was tuned. Rank correlation (Spearman), where 1.0 is the same order:

| Formula | Correlation |
|---|---|
| **The one used** | 0.97 |
| Highest loss anyone mentions | 0.92 |
| Sum of all losses per person | 0.86 |
| Mean of all losses | 0.75 |
| Only the tone | -0.60 |

The word (low, moderate, high, very high) agrees in 29 of 30. The weights and limits were tuned on the same 30 examples, and the judge also wrote the formula. Expect lower numbers on new examples and with other judges.

## How fast is it, and how much memory does it need?

One made-up archive per size, with 60 subreddits, long and short texts, and a known problem in one text of 16. The model is simulated and answers at once, so **the waiting time for a real provider comes on top**. Cloud machine with 4 cores (Intel Xeon, 2.6 GHz).

| Texts | Depth | Read by the model | Time | Highest memory | Database |
|---|---|---|---|---|---|
| 10,000 | Quick | 400 | 23 s | 246 MB | 5 MB |
| 100,000 | Quick | 400 | 67 s | 250 MB | 49 MB |
| 100,000 | Standard | 2,000 | 1 min 43 s | 300 MB | 49 MB |
| 100,000 | Standard, one problem | 2,000 | 1 min 43 s | 302 MB | 49 MB |
| 100,000 | Thorough | 8,000 | 3 min 38 s | 474 MB | 49 MB |
| 1,000,000 | Standard | 2,000 | 10 min 39 s | 344 MB | 492 MB |
| 100,000 | Quick, all languages | 400 | 67 s | 655 MB | 49 MB |

The packed file with a million texts is 64 MB. Short tests ran on the same machine during that measurement, so its time is somewhat too high.

Where the time goes, 100,000 texts at standard depth:

| Step | Seconds | Grows with |
|---|---|---|
| Import | 7 | Size of the material |
| Choose subreddits | 5 | Nothing, at most 800 texts are compared |
| Filter and first score | 38 | Size of the material |
| Compare by meaning, shorten and read | 47 | Depth |
| Group, rank, deep analysis, report | 4 | Number of problems found |

The two largest steps were made faster after measuring. The compressed sentence models compare about three times as many texts per second (300 against 80). The first score went from 8.9 to 4.8 seconds per 10,000 texts without changing a single result. The same code can differ by a few seconds from one run to the next on this machine.

## How much AI use?

From the same runs, 100,000 texts. Tokens are counted roughly (characters / 3.6) from the real prompts and the simulated answers.

| Depth | Calls | Tokens in | Tokens out, visible | Cost of these with the default models | Estimate shown before the start |
|---|---|---|---|---|---|
| Quick | 38 | 157,000 | 65,000 | 0.24 USD | 1.14 USD |
| Standard | 129 | 690,000 | 265,000 | 0.55 USD | 1.52 USD |
| Standard, one problem | 111 | 581,000 | 261,000 | 0.30 USD | 0.71 USD |
| Thorough | 435 | 2,689,000 | 581,000 | 0.98 USD | 2.94 USD |

The estimate is higher on purpose. It includes a guess for hidden reasoning, and real writers vary their words more than the made-up archive does, so more groups reach the expensive model. After five real calls of a kind the tool uses its own averages instead of the guess.

Expected cost before the start, in USD, for the providers that are built in. Ten problems in depth. Quick, standard and thorough:

| Provider | Models | Find problems | One problem |
|---|---|---|---|
| Anthropic (default) | Haiku 5.5 + Opus 5.6 | 1.14, 1.52, 2.94 | 0.34, 0.71, 2.13 |
| Anthropic, cheaper | Haiku 5.5 + Sonnet 5.6 | 0.59, 0.84, 1.79 | 0.18, 0.44, 1.38 |
| OpenAI or OpenRouter | GPT-6 Luna + GPT-6.1 Terra | 0.32, 0.51, 1.22 | 0.11, 0.30, 1.01 |
| OVHcloud (EU) | gpt-oss 120B + DeepSeek V4.1 Flash | 0.11, 0.24, 0.74 | 0.05, 0.18, 0.69 |
| Google | Gemini 3.5 Flash-Lite + 3.8 Flash | 0.58, 1.21, 3.57 | 0.25, 0.88, 3.24 |
| Groq, free with daily limits | gpt-oss 20B + 120B | 2, 5, 17 days | 1, 5, 17 days |

Alternatives that were not chosen: reading all 100,000 texts with the cheap model would cost about 8 USD instead of 0.15, and reading the 2,000 best with the strong model about 6 USD.

## What the automatic tests prove

366 tests run on every change, on Windows, macOS and Linux and with Python 3.11, 3.13 and 3.14. They use made-up material with known answers and never call a paid API.

| Area | Proved |
|---|---|
| Counting | People, discussions, mentions, opposite experiences and subreddits in the report equal counts made directly from the labels, for all ten problems |
| Repeatable | The same question twice gives the same report and no new calls. Also the same without stored answers and with answers arriving in random order. |
| Caution | Too little evidence is never presented as confirmed. Useless answers from a model give less, never guesses. |
| Sources | Invented quotes, unknown numbers, missing or unknown sources and rejected claims never reach the report |
| Stop and resume | Stopped at eight different points and resumed: the same final report, and no answered call is made again |
| Budget | Never passed, also with calls side by side. Goes on where it stopped when the budget is raised. |
| API errors | Wrong or missing key, limit, timeout, network error, broken or cut answer, refusal, no credit |
| Reports | Page, PDF, Markdown and JSON hold the same content in both languages. Links work. The demo and unfinished analyses are marked on every page. |
| Pictures | Every counted person is one dot, in the page and in the Markdown file. Bars and tables add up to the same people. |
| Privacy and security | No writer name is stored. Keys are never shown again. Only your own browser gets in. Text from others is never run as code. |
| Old versions | All tests also pass with the oldest versions of the libraries that the package allows. Reports saved by version 1.0 still open. |

**Against the real services**, on 2026-12-25: one question with a made-up key was sent to OpenAI, Groq, OVHcloud, Gemini and OpenRouter. It costs nothing, since they refuse it. All five were reached, and the tool says that the key is wrong. That test found an error: OVHcloud answers "forbidden" and Gemini "bad request" to a wrong key, which the tool first described as something else. Anthropic was not tested this way.

## Can everyone read the pages?

Checked on 2026-12-25 with version 1.1.0 and the demo's texts.

| Check | Result |
|---|---|
| Rules for accessibility (axe-core 4.14.1): 15 pages, each in light and dark and at 1,280 and 390 pixels | No faults |
| Contrast of every text on 12 of these pages, in the same four looks | All above the limit of WCAG AA |
| 8 pages at 11 widths from 320 to 1,920 pixels | Nothing outside the page, cut off or on top of something else |
| Words and dates on 14 pages at 5 widths from 320 to 1,280 pixels | None broken without a hyphen, except names of files and folders |

Only tried in Chromium, which Chrome and Edge are built on. Not tried in Firefox or Safari, or with a screen reader.

[Mozilla's table of browser support](https://github.com/mdn/browser-compat-data) (8.1.14) says that Firefox and Safari know every style that shapes the pages on screen. Fields that grow with their text need Firefox 152 or Safari 26.2. In older versions they keep a fixed width, which was tried.

## Not measured

| What | Why | What you can do |
|---|---|---|
| That a real provider accepts and answers the tool's questions | Needs a key. The questions follow the providers' documentation. A free question without a key was tried at OVHcloud, but the limit for that internet address was already used up. | *Save and test the key* in the settings, then `rpf benchmark` |
| How well the AI models find, judge and describe problems | No paid calls | `rpf benchmark`, about 0.35 USD with the default models |
| Real Reddit material | No approved access, and no material with a clear right to use | Import your own and check the sources in the report |
| The connection to Reddit's API | No approved access. Tested against a simulated server with Reddit's documented answers. | `rpf doctor` tests your access |
| Real cost | Depends on hidden reasoning, which providers bill as output | The first calls correct the estimate, and the budget is a hard limit |
