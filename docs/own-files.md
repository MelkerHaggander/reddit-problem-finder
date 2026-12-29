# Your own files

The app [reads forums by itself](sources.md) and needs no files for that. This page is for you who have texts of your own, such as an export from a forum that you run. The [last part](#reddit) is about access that Reddit has already approved.

## Import files

1. Open the page *Material* in the app, choose one or more files and confirm that you may use them.
2. Press *Import*. The texts are read on your computer, and usernames become codes before anything is saved.
3. Choose *Your own files* on the start page and start the analysis as usual.

In the terminal, `fpf import FILES` does the same. The files can be of any size and are read as a stream.

| Format | Notes |
|:---|:---|
| CSV | With a header row |
| JSON Lines (`.jsonl`, `.ndjson`) | One post or comment on each line |
| JSON (`.json`), up to 200 MB | A list of posts and comments |

All of them can be packed as `.zst` or `.gz`. Several files can be imported together. Archives and exports from Reddit are read as they are.

### What a file must hold

This is a complete file in JSON Lines, with one post and one answer to it:

```json
{"forum": "forum.example.org", "link": "https://forum.example.org/t/7", "title": "Everything twice", "body": "We write every order in two systems.", "author": "anna", "created_utc": "2026-05-01"}
{"forum": "forum.example.org", "link": "https://forum.example.org/t/7#2", "thread": "https://forum.example.org/t/7", "body": "Same here, every single day.", "author": "bo", "created_utc": "2026-05-02"}
```

A CSV file has the same names in its first row.

| Field | Needed | What it is for |
|:---|:---|:---|
| `forum` | yes | The web address of the forum. Texts without one are skipped. |
| `title`, `body` | one of them | The text. `text` and `content` also work for `body`. |
| `author` | recommended | Tells people apart. Without it each discussion counts as one person. |
| `created_utc` | recommended | When it was written. `created`, `date`, `created_at` and `timestamp` also work. Without it a text is left out of change over time. |
| `link` | recommended | The address of the text. Without it the report has no link to the source. |
| `thread` | for answers | The address of the first post in the discussion |

Texts without addresses can have `id` instead of `link`, and the id of the first post in `thread`.

### May you use the texts?

Before the import you confirm that you may use the files for analysis. The right can come from the forum's own terms, from permission by those who run it, from a research agreement, or from an archive whose terms allow your use. The app does not judge whether an archive is lawful for you.

## Sending texts to an AI service

The rules of many forums do not mention sending texts to an outside AI service for analysis. For all texts, whatever their source, the app:

- asks for your consent once per service, with a link to its terms,
- sends only the texts chosen for reading, without usernames, links, mail addresses and phone numbers,
- includes only services whose terms were read, and says plainly when a service may use the texts.

If the analysis is commercial, or if you are unsure, ask the forum or a lawyer first.

## Personal data

Posts can contain personal data, also about health. In the EU the GDPR applies to you as the user of the app. The app replaces usernames with a code that only works on your computer, never tries to identify anyone, and keeps everything in a folder that only your user account can open. When an analysis is done, only the texts behind the report stay in it. Imported files stay until you delete them on the page *Material*. Quotes in a report can still be found with a search engine, so think before you publish a report.

## Reddit

Reddit is not needed, and it is closing its open interface. This was looked up on 2026-12-24 in several articles that agree with each other. Reddit's own pages about the closing could not be opened from the development environment.

| What | When |
|:---|:---|
| New API keys are no longer self-service. Each use needs approval under the Responsible Builder Policy. | Since 2025-11-11 |
| New requests for the public API are refused | Since 2026-10-31 |
| RSS feeds are closed | Since 2026-11-13 |
| Apps that are not registered lose access | From 2027-01-12 |
| The public Data API closes for those who still have it | March 2027 |

Sources: [TechRepublic](https://www.techrepublic.com/article/news-reddit-rss-public-api-shutdown/), [ppc.land](https://ppc.land/reddit-to-halt-public-data-api-access-in-march-2027-as-14-000-apps-register/), [Reddit Watch on the closure](https://redditwatch.org/issues/reddit-rss-shutdown-public-api-closure-2026), [Reddit Watch on the policy](https://redditwatch.org/issues/reddit-responsible-builder-policy-api-lockdown-2025).

What remains according to the same sources is Reddit's own app platform (Devvit), the research programme Reddit for Researchers, and contracts with Reddit.

### If you already have approved access

Enter the client id and secret in *Settings* under *Sources* and confirm that your approval covers this use, including sending texts to an AI service. The connector uses [PRAW](https://praw.readthedocs.io) with read-only access.

- It stays under the limit that Reddit reports (100 calls per minute per client) and waits when told to. It never works around a limit.
- Reddit's lists end after about 1,000 posts. Older posts can be missing, and the report says so.
- Fetched texts are deleted after 2 days by default. When they are needed again, they are fetched again, so posts that have been deleted since then disappear.
- It has only been tested against a simulated Reddit server. No real access was available during development.

Reddit's [Data API Terms](https://redditinc.com/policies/data-api-terms), last revised on 2026-07-20 and read on 2026-12-25, say this about the data:

- Commercial use, research above the rate limits, and every use that the terms do not expressly permit need a separate agreement with Reddit. The terms do not mention sending texts to an AI service, so make sure that your approval covers it.
- User content may not be used to train an AI model without permission from those who hold the rights. This app never trains one.
- Data may only be kept for the approved use. When your access ends, everything that was fetched must be deleted.
