# R-Shortz hourly poster

Every hour, GitHub runs `post.py`, which posts the next episode from the
rshortz-videos queue to YouTube as public, then records it in `state.json`.

- Held episodes are listed under `held` in `state.json` (Ep56 for now).
- The YouTube sign-in lives only in the repo secret `YOUTUBE_AUTH`.
- To post right away, open Actions, pick "Post next R-Shortz episode", press Run workflow.
