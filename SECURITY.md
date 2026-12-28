# Security

## Report a security hole

Report it in private with this form: [Report a vulnerability](https://github.com/MelkerHaggander/forum-problem-finder/security/advisories/new). Only you and the maintainer can see it. Please do not open an issue, since everyone can read those.

Tell what can happen, how to make it happen, the version (`fpf --version`) and the system. Leave out API keys and personal details. An answer can take some days.

Fixes go into the next release. Older versions are not fixed.

## What counts

- Another program or a web page can reach the app or its data without the secret link.
- An API key ends up in a log, a report or at another address than the provider's.
- A text from a forum, a file or an AI model runs as code, or makes the app do something else than analyse it.
- Usernames, mail addresses or phone numbers are sent to the AI service although they should have been removed.
- The app calls an address that it should refuse, such as one on the user's own network.

Someone who already controls your user account can read your analyses. The app cannot protect against that.

[Architecture](docs/architecture.md#security-and-privacy) tells how the app is protected today.
