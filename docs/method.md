# How problems are measured and ranked

All counts and scores are plain arithmetic in `src/fpf/pipeline/rank.py`. The AI models read and word things. They never set a number. The same labels always give the same scores and the same order.

## Which texts are read

How forums and discussions are chosen and fetched is described in [Sources](sources.md#how-the-app-chooses-for-your-question). This is about what has been fetched or imported.

Every text gets a free local score, and the best scored texts are read first. A low score never removes a text. Only noise is removed: duplicates, cross-posts, ads, bots, deleted texts, texts under four words, and other languages when the user has chosen one.

1. **Words.** Signals in English and Swedish for obstacles, burdens, workarounds, missing solutions and first person, plus the words of the topic. Fast enough for every text.
2. **Meaning.** The best texts by words, four for each one that can be read, are compared with the plan and with labelled examples by a local sentence model. A long text is judged on its best passage of about 45 words. The topic words still count. 300 texts drawn at random show what is normal in the material.
3. **Reading.** The cheap AI model reads the texts in that order, at most 25 from one discussion and 5 from one person until others have had their turn. With several sites, 30 % of the reading is split evenly between them and the rest goes to where problems turn up. It stops at the depth limit (400, 2,000 or 8,000 texts), at the budget, or when two groups of 200 texts in a row give under 4 % problems.
4. **Random check.** 40, 80 or 150 of the unread texts are drawn at random and read too. The report states how many problems the order may have missed, as a 95 % interval (Wilson).

A text over 4,000 characters is sent as its beginning and the parts of the rest that look most like a problem, with `[...]` where something is left out.

Each text gets one label: problem, opposite experience, neutral question, joke, hypothetical, hearsay or other. Only the first two can carry mentions.

## Frequency

| Measure | Meaning |
|:---|:---|
| People | Unique writers who describe the problem as their own or as something they saw. Ten posts by one person are one person. |
| Discussions | Unique threads. Cross-posts count as one. |
| Mentions | Texts, including repeated ones. Shown, but not used for ranking. |
| Per 100 texts read | Per forum, so that a large forum does not look worse only because it is large. |

General claims ("everybody knows that...") are shown but not counted as people. Unknown writers count as one person per discussion.

Frequency score = 100 · ln(1 + people) / ln(1 + max(30, most people behind any problem)). The scale is logarithmic: going from 3 to 6 people matters as much as going from 30 to 60. With several sites, *people* is the adjusted number below.

### Large and small sites

A site is an address that is asked for texts: Hacker News, GitHub, all of Lemmy, or one independent forum. Far more texts come from a large site than from a small one, so the large one would decide which problems look common. The number of people is therefore adjusted, as if equally many texts had been read on every site:

adjusted number = texts read · mean over the sites of (people + 1) / (texts read there + n)

Here n is the number of texts in which one person with the problem is usually found. The extra person on every site is there for caution. Without it, a single voice on a tiny site could count as many.

An example with 1,000 texts read on one site and 100 on another:

| The same 30 people | Adjusted number |
|:---|---:|
| All on the large site | 20.5 |
| 20 on the large site and 10 on the small one | 55.4 |

The adjusted number is used for the frequency score and the order, and stands in the table of scores. Everywhere else the report shows the people as they were counted, and so do the rules for evidence. [Results](results.md#does-the-adjustment-between-sites-help) shows how well it works. With imported files or a single site nothing is adjusted.

## Severity

The model notes only what the writer states, from level 1 to 3, in nine dimensions. A dimension nobody mentions is shown as unknown and is never filled in.

| Part | Weight | Dimensions |
|:---|---:|:---|
| What people lose | 70 % | time (1.0), money (1.1), productivity (0.9), harm (1.2), given-up goals (1.2) |
| How lasting it is | 22 % | recurrence, duration, no solution |
| How it feels | 8 % | frustration |

1. Each person counts once per dimension, with their highest level.
2. The level of a dimension is the mean, pulled toward 1.5 as if one silent average person were added. A single loud voice cannot decide alone.
3. Levels 1, 2 and 3 become 17, 50 and 83 points. A loss mentioned by less than half of the people is lowered, at most to half.
4. The worst loss counts for 75 % and the second worst for 25 %.
5. The sum is stretched so that the used range fills 0 to 100. Words: low under 27, moderate from 27, high from 52, very high from 66.

An angry tone is not severity. If everyone is as frustrated as possible and says nothing else, the score stays under 18 of 100, which is low.

## The dots

The pictures in the report show the counted people themselves.

| In the picture | Means |
|:---|:---|
| A dot | One of the people behind the problem |
| A capsule | One discussion. Someone who wrote in several is drawn once, in one of them. |
| The colour | The highest level of loss that the person states: 1 mild, 2 clear, 3 hard |
| A ring | The person names no loss of time, money, productivity, health or goals |
| A number in a dot | A quote by that person |
| A grey dot | Someone who describes the opposite. In reports from version 1.0 every dot is grey, since the levels were not saved. |
| A bar | Too many people for dots: over 150 in the overview or 400 in the picture of one problem. The length is the number and the colours are the same. |

The colour shows only what people lose. The severity score also counts how lasting the problem is and how it feels.

"Most say at least" in the tables is the highest level that more than half of the people reach. If two of four lose large sums, one noticeable sums and one small sums, the table says noticeable sums.

## Rank

Score = evidence factor · (weights · scores). Consequences = share of the people who name a concrete consequence or a loss of level 2 or more. Spread = 60 % discussions (logarithmic) and 40 % share of the read forums.

| Purpose | Frequency | Severity | Consequences | Spread |
|:---|---:|---:|---:|---:|
| General | 35 % | 35 % | 15 % | 15 % |
| Business ideas | 30 % | 30 % | 25 % | 15 % |
| Product development | 40 % | 25 % | 20 % | 15 % |
| Understanding an industry | 40 % | 25 % | 10 % | 25 % |

The planning model picks one of the four from the purpose the user typed. The user can also rank on frequency or severity alone.

**Evidence.** The factor goes from 0.5 for one person to 1.0 at three times the user's minimum (3 by default). Below the minimum a problem gets no rank, whatever its score.

| Level | Rule |
|:---|:---|
| Insufficient | Fewer people than the minimum |
| Weak | Enough people, but under 5 people or under 3 discussions |
| Moderate | At least 5 people in 3 discussions |
| Strong | At least 10 people (or twice the minimum) in 5 discussions |

## Change over time

The share of read texts with the problem is compared between the first and second half of the period with a two-proportion z-test (95 %). Shares are used since material often holds more texts from some months. With fewer than 12 mentions or 4 months the report says that the change is unknown. The chart leaves out months with fewer than 5 read texts.

## The verdict on a single problem

Fixed rules, so that the answer does not depend on how a model feels about the question. `m` is the user's minimum. The first line that fits decides.

| Verdict | Rule |
|:---|:---|
| Spoken against | Under m people have the problem, and at least m (never under 3) describe the opposite |
| Not enough evidence | Under m people |
| Mixed | At least as many describe the opposite |
| Clearly supported | At least 10 people (or 2 · m) in 5 discussions, and opposite experiences at most 30 % of that number |
| Mixed | As above, but over 30 % |
| Some support | Everything else |

## Checks before the report

| Check | What happens |
|:---|:---|
| Quotes | Every quote must stand word for word in the source text. A mention without one is not counted. |
| Grouping | A second model compares every mention with the definition of its problem. Misplaced ones are moved or removed. |
| Claims | Every claim must cite quotes in the same report. A second model checks each claim against them. Unsupported claims are removed, partly supported ones are marked. |
| Numbers | A number in a claim that is not in its sources removes the claim. |
| Double counting, order, references | Recomputed from the stored values. A mismatch is shown as failed in the report. |

Claims are marked as observation, AI interpretation or hypothesis. Ideas for improvement are always hypotheses.

## What the numbers do not say

- People who write in forums are not a sample of the audience. No number applies to the population.
- Someone who writes on two sites counts as two people, since names are not compared between sites.
- The most promising texts are read first, so shares are higher than in the whole material.
- The weights are judgements. The severity formula and its words were fitted on 30 made-up examples judged by the AI assistant that built the tool. See [results](results.md).
