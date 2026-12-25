# Getting Reddit material

The tool does not download anything from Reddit on its own. You either import files you have the right to use, or connect your own approved API access. This page explains why.

Looked up on 2026-12-24. Reddit's own pages could not be opened from the development environment, so the facts below come from several articles that agree with each other. **Check Reddit's own terms before you rely on them.**

## The situation

| What | When |
|---|---|
| New API keys are no longer self-service. Each use needs approval under the Responsible Builder Policy. | Since 2025-11-11 |
| New requests for the public API are refused | Since 2026-10-31 |
| RSS feeds are closed | Since 2026-11-13 |
| Apps that are not registered lose access | From 2027-01-12 |
| The public Data API closes for those who still have it | March 2027 |

Sources: [TechRepublic](https://www.techrepublic.com/article/news-reddit-rss-public-api-shutdown/), [ppc.land](https://ppc.land/reddit-to-halt-public-data-api-access-in-march-2027-as-14-000-apps-register/), [Reddit Watch on the closure](https://redditwatch.org/issues/reddit-rss-shutdown-public-api-closure-2026), [Reddit Watch on the policy](https://redditwatch.org/issues/reddit-responsible-builder-policy-api-lockdown-2025).

What remains according to the same sources is Reddit's own app platform (Devvit), the research programme Reddit for Researchers, and contracts with Reddit. Commercial use of the data needs a contract. Training AI models on Reddit content is forbidden without permission. This tool never trains a language model.

So **importing files is the main path**, and the API connector is for those who already have approved access.

## Path 1: import files

Files are read on the page *Material* or with `rpf import`. They can be of any size and are read as a stream.

| Format | Notes |
|---|---|
| JSON Lines (`.jsonl`, `.ndjson`), one post or comment per line | The format of the common Reddit archives |
| JSON (`.json`), up to 200 MB | A list, or Reddit's own listing format with nested replies |
| CSV | With a header row. Reddit's own export of your account works too. |

All of them can be packed as `.zst` or `.gz`. Several files can be imported together.

| Field | Needed | Recognised names |
|---|---|---|
| Text | yes | `title`, `selftext`, `body`, `text`, `content` |
| Subreddit | yes | `subreddit`, else from the link or a file name such as `nursing_comments.zst`. Texts without one are skipped. |
| Time | recommended | `created_utc`, `created`, `date`, `created_at`, `timestamp`. Without it a text is left out of change over time. |
| Writer | recommended | `author`. Without it people cannot be told apart, and each discussion counts as one person. |
| Id and thread | recommended | `id`, `link_id`, `parent_id`, `permalink`. Without them there are no source links. |

Before the import you confirm that you may use the files for analysis. Material can come from your own export of data Reddit gave you, from a research agreement, or from an archive whose terms allow your use. The tool does not judge whether an archive is lawful for you.

## Path 2: your own API access

Enter the client id and secret in *Settings* and confirm that your approval covers this use, including sending texts to an AI provider. The connector uses [PRAW](https://praw.readthedocs.io) with read-only access.

- It stays under the limit that Reddit reports (100 calls per minute per client) and waits when told to. It never works around a limit.
- Reddit's lists end after about 1,000 posts. Older posts can be missing, and the report says so.
- Fetched texts are deleted after 2 days by default. When they are needed again, they are fetched again, so posts that have been deleted since then disappear.
- It has only been tested against a simulated Reddit server. No real access was available during development.

## Sending texts to an AI provider

Reddit's terms, as described in the sources, do not say clearly whether texts may be sent to an outside AI provider for analysis. This is an open legal question. The tool therefore:

- asks for your consent once per provider, with a link to its terms,
- sends only the texts chosen for reading, without usernames, links, mail addresses and phone numbers,
- includes only providers whose terms were read, and says plainly when a provider may use the texts.

If the analysis is commercial, or if you are unsure, ask Reddit or a lawyer first.

## Personal data

Posts can contain personal data, also about health. In the EU the GDPR applies to you as the user of the tool. The tool replaces usernames with a code that only works on your computer, never tries to identify anyone, and keeps everything in a folder that only your user account can open. When an analysis is done, only the texts behind the report stay in it. Imported files stay until you delete them on the page *Material*. Quotes in a report can still be found with a search engine, so think before you publish a report.
