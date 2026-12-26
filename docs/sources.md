# Where the texts come from

The tool reads forums that have opened an interface for programs. It chooses sources and forums by itself from your question. You need no account and no key for this, and Reddit is not needed.

The rules and limits below were read at each source on 2026-12-25 and 2026-12-26. They change. This page is not legal advice.

## The sources

| Source | What people write about | How it is read | Key |
|---|---|---|---|
| [Hacker News](https://news.ycombinator.com/) | Tech, work, companies, money, science, health, everyday tools | The [search interface](https://hn.algolia.com/api), which covers all posts and comments | None |
| Independent forums on Discourse | 44 forums with one subject each, such as cars, bookkeeping, smart homes, work at sea and beekeeping | Each forum's own data pages. First lists of discussions, then the discussions that fit best. | None |
| [Lemmy](https://lemmy.world/) | 88 communities much like subreddits: everyday life, jobs, money, health, hobbies and tech | The interface of lemmy.world, which also holds copies of communities on other servers | None |
| [GitHub](https://github.com/) | Error reports and requests in all public projects. Only asked when the question is about software or devices. | The [search interface](https://docs.github.com/en/rest/search/search) for issues, then their comments | [Optional](#a-key-from-github) |
| [Reddit](https://www.reddit.com/) | Every subject | Only with access that Reddit has already approved. See [Reddit and your own files](reddit-access.md). | Needed |

The page *Settings* lists every forum with its subject and licence. You can also [import your own files](reddit-access.md#path-1-import-files) from any forum.

**What the sources are good and bad for.** They lean toward tech, hobbies and everyday life among people who write English. Other subjects can be thin. There is no forum for people who work in healthcare in the list, for example. The report counts what was found and says when the evidence is too weak.

## What each source allows

| Source | Fetching by programs | Keeping texts for a while | Letting an AI model read them | Commercial use |
|---|---|---|---|---|
| Hacker News, [terms](https://www.ycombinator.com/legal/) | Not the web pages. The texts are also made public through open interfaces, and those are used. | Nothing found | Nothing found | Not without permission |
| Independent forums, terms on each forum under `/tos` | Where the forum's rules allow it | Yes, through the licence | Not where the forum says no | Most only non-commercial |
| Lemmy, [terms](https://legal.lemmy.world/tos/) | "Any provided method", in good faith | Nothing found | Not where the server says no | Nothing found |
| GitHub, [terms](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service) and [acceptable use](https://docs.github.com/en/site-policy/acceptable-use-policies/github-acceptable-use-policies) | Yes, through the interface | Yes | Yes | Yes, but personal details may not be sold or used for unsolicited messages |
| Reddit, [terms](https://redditinc.com/policies/data-api-terms) | Only for the use that Reddit approved | Only while the approval lasts | Never for training. Otherwise nothing found. | Needs an agreement with Reddit |

*Nothing found* means that no rule about it was found, not that it is allowed. Every report ends with what the texts behind it may be used for. If a report is for business, GitHub has the clearest rules. For the others, ask the site or a lawyer first.

## How a forum is asked

Before anything is read from an independent forum, the app opens the forum's own `robots.txt` and terms. It asks again when the answer is a week old. For Lemmy it asks lemmy.world and the community's own server. A forum is left alone when

- `robots.txt` closes the lists or the discussions to programs,
- it shuts out AI tools that fetch pages for a person (ChatGPT-User, Claude-User, Perplexity-User, MistralAI-User or Google-NotebookLM), since this tool does the same,
- it carries a [content signal](https://contentsignals.org/) that says no to use as input to AI, or allows use only as a reference,
- its terms forbid automatic reading,
- its terms are not in English or cannot be read, since the app then does not know.

The report names the forums that were left out, with the reason. A forum that only shuts out programs that collect texts for training is read, since nothing is trained here.

The terms are searched for sentences that forbid automatic reading. A ban in unusual words can be missed, so read the terms yourself if much depends on it.

The app never logs in, never pretends to be a browser and never goes around a wall. It tells its name and version in every call. It waits at least a second between two calls to the same site, and half a second at Hacker News, which allows 10,000 calls an hour. When a site asks for a pause, it gets one.

## How the lists were chosen

**Independent forums.** 268 forums on Discourse were looked at. 44 were kept. They are active and in English, open to programs, have no ban in their terms, and let everyone reuse contributions under a Creative Commons licence (41 under BY-NC-SA 3.0, which does not allow commercial use). Two forums for patients were left out although their licence allows reuse, since they are small and the texts are sensitive.

**Lemmy.** 148 communities were measured on their 50 newest posts and, for some, their 50 newest answers. 88 were kept: those where at least 12 of the posts or 18 of the answers tell something in the first person. Communities for jokes, news, politics and campaigns were left out, and so were small support groups on sensitive subjects. Many of the 88 are small. Mechanic Advice had 15 posts in a year.

## How the app chooses for your question

1. The planning model sees the list, with a few words about each forum, and picks those that fit. Hacker News is always asked.
2. Each pick is asked for permission. Its newest texts are compared with your question, and the closest are chosen.
3. Lists and searches in the chosen forums give discussions, far more than there is time to open. Those that seem closest to the question are opened. On Hacker News two things decide: how close the headline or the best comment found is, and how many comments the search found there. That [found more than the headline alone](results.md#are-the-right-discussions-opened). Elsewhere only headlines are known. They decide, with some weight on many answers.

| Depth | Lemmy communities, at most | Independent forums, at most | Discussions opened: Hacker News, Lemmy, each forum, GitHub (with key) | Time for fetching, at most about |
|---|---|---|---|---|
| Quick | 4 | 3 | 30, 40, 25, 15 (40) | 1 minute |
| Standard | 8 | 6 | 100, 150, 80, 30 (150) | 4 minutes |
| Thorough | 14 | 10 | 300, 400, 250, 45 (400) | 12 minutes |

The sites are read side by side. If one does not answer, the others go on, and the report says what is missing. How the count is evened out between large and small sites is explained in [Method](method.md#large-and-small-sites).

## A key from GitHub

Without a key, GitHub allows 60 calls an hour and 10 searches a minute from one internet address. With a free key it is 5,000 and 30, so more answers are read. [Make one](https://github.com/settings/personal-access-tokens/new) without any permissions. Every such key [can read public projects](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens), and the app reads nothing else. Add it on the page *Settings*, where it is kept in your computer's key store, or in the environment variable `RPF_GITHUB_KEY`.

## Storage and privacy

- Fetched texts are deleted after 2 days. You can set 0 to 30 days. When they are needed again they are fetched again, so what was deleted at the source disappears here too.
- The texts behind a finished report stay in it until you delete the analysis.
- Usernames become a one-way code before storage. The app never compares names between sites. Someone who writes on two sites is therefore counted twice, and the report says so.
- What is sent to the AI provider, and what is removed first, is described in [Architecture](architecture.md#security-and-privacy).

## Languages

The forums are in English. You can ask in Swedish and get the report in Swedish. Quotes stay in English.

No large Swedish forum was found that is open to a tool like this. SweClockers and the Lemmy server feddit.nu shut out AI tools, and no interface was found for Flashback or Familjeliv. The Lemmy community `sweden@lemmy.world` is in Swedish and can be named by hand, but most of its posts are links to news. For other languages, import your own files.

## What was left out

| Source | Reason |
|---|---|
| Stack Exchange, with Stack Overflow | Its [policy](https://stackoverflow.com/legal/acceptable-use-policy) forbids automatic collection for building, testing or improving AI tools without written consent |
| Discussions on GitHub | Can only be read through another interface (GraphQL) that needs a key, and could not be tested. Issues are read instead. |
| 4chan | Only 5 of 77 boards tell writers apart, so people cannot be counted |
| SweClockers | `robots.txt` shuts out AI tools that fetch pages for a person |
| Flashback, Familjeliv | No interface for programs was found |
| Byggahus | `robots.txt` closes its interface to programs |
| Forums on Discourse whose terms forbid automatic reading, such as those of SmartThings, Framework, Hugging Face, freeCodeCamp and n8n | The ban is part of Discourse's newer standard terms |
| Lemmy servers that say no to AI tools, such as lemmy.ml, lemmy.zip, sh.itjust.works and sopuli.xyz | Their communities are not read through lemmy.world either |
| Hacker News' own interface | Has the same texts but no search |

Large sites that were not looked at closely, such as Quora, Facebook and X, are not in the table.

## Change the sources

| You want to | Do this |
|---|---|
| Switch off a source for good | *Settings*, *Sources* |
| Read only some sources this time | *More settings* on the start page, or `rpf analyze --source lemmy` |
| Read a certain forum | Write its address under *More settings*, such as `forum.manager.io`, `selfhosted@lemmy.world` or `github.com/home-assistant/core`. In the terminal: `--forum`. |
| Add a forum to the list | A few lines in `src/rpf/resources/sources.yaml` |
| Add a new kind of source | See [Architecture](architecture.md#change-or-extend) |

A forum you name yourself can be any that runs on Discourse, or any community that lemmy.world knows. It is asked for permission in the same way, but the app does not know its licence.
