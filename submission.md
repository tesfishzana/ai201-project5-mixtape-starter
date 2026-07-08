# Mixtape Bug Hunt — Submission Doc

## Codebase Map

### Main Files and Roles

**`app.py`**  
Flask application factory (`create_app()`). Initializes SQLAlchemy (`db`), registers all four route blueprints under their URL prefixes (`/songs`, `/playlists`, `/users`, `/feed`), and calls `db.create_all()` to ensure tables exist. The `db` object is imported by every model and service that needs database access.

**`models.py`**  
Defines all six SQLAlchemy models: `User`, `Song`, `Tag`, `ListeningEvent`, `Rating`, `Playlist`, and `Notification`. Also defines three association tables:
- `friendships` — symmetric many-to-many between users
- `song_tags` — many-to-many between songs and tags
- `playlist_entries` — many-to-many between playlists and songs, with extra columns (`position`, `added_by`, `added_at`)

Key design decisions: ratings are their own `Rating` model with a unique constraint per user+song; streaks are stored as a counter (`listening_streak`) and a timestamp (`last_listened_at`) directly on `User`; playlist song order is tracked via a `position` integer column in `playlist_entries`.

**`routes/songs.py`** — Exposes `GET /songs/search`, `GET /songs/<id>`, `POST /songs/<id>/rate`, `POST /songs/<id>/listen`. Delegates to `search_service`, `notification_service`, and `streak_service`.

**`routes/playlists.py`** — Exposes playlist CRUD and `POST /playlists/<id>/songs`. Delegates to `playlist_service` and `notification_service`.

**`routes/users.py`** — Exposes user profile, streak, and notification endpoints. Delegates to `streak_service` and `notification_service`.

**`routes/feed.py`** — Exposes `GET /feed/<id>/listening-now` and `GET /feed/<id>/activity`. Delegates to `feed_service`.

**`services/streak_service.py`** — `record_listening_event()` creates a `ListeningEvent` and calls `update_listening_streak()`. The streak logic compares today's date against `user.last_listened_at` to decide whether to increment, leave unchanged, or reset to 1.

**`services/feed_service.py`** — `get_friends_listening_now()` queries `ListeningEvent` for all friends within a recency window, deduplicates to one entry per friend (most recent), and returns friend+song+timestamp dicts.

**`services/search_service.py`** — `search_songs()` queries `Song` with a case-insensitive LIKE filter on title and artist. Uses an `outerjoin` to the `song_tags` association table.

**`services/notification_service.py`** — `create_notification()` is the low-level helper. `add_to_playlist()` and `rate_song()` are the business-logic functions that save data and (should) call `create_notification()`. `get_notifications()` retrieves notifications for a user.

**`services/playlist_service.py`** — `get_playlist_songs()` queries songs via `playlist_entries` ordered by `position`. `create_playlist()` and `get_playlist()` handle playlist metadata.

**`seed_data.py`** — Creates 5 users, 13 songs, 3 playlists, and 10 tags in a fresh SQLite database for local testing.

---

### Data Flow: User Rates a Song (and Notification is Sent)

1. Client sends `POST /songs/<song_id>/rate` with `{ "user_id": "...", "score": 4 }`.
2. `routes/songs.py` → `rate()` parses the JSON body and calls `notification_service.rate_song(user_id, song_id, score)`.
3. `notification_service.rate_song()` validates the score (1–5), fetches the `Song` and `User` from the DB, then upserts a `Rating` row.
4. After saving the rating, **if the rater is not the song's sharer**, it should call `create_notification(song.shared_by, "song_rated", "...")` to notify the original sharer.
5. `create_notification()` inserts a `Notification` row and commits.
6. The route returns the `Rating` dict with HTTP 201.

---

### Patterns Noticed

- **Route → Service delegation:** Every route does only input parsing and response formatting. All business logic lives in services. Routes never touch `db` directly.
- **UUID primary keys:** All models use string UUIDs (`generate_uuid()`) instead of auto-increment integers.
- **UTC everywhere:** All timestamps use `datetime.now(timezone.utc)`.
- **No auth layer:** The API trusts `user_id` from the request body — this is a learning project without authentication middleware.

---

## Bug Fixes

---

### Bug #1 — Listening streak resets every Sunday

**File:** `services/streak_service.py`

**Root Cause:**  
In `update_listening_streak()`, the condition for incrementing the streak was:
```python
elif days_since_last == 1 and today.weekday() != 6:
```
`today.weekday() == 6` means today is Sunday. So if a user listens on Sunday (even after listening on Saturday), the `and today.weekday() != 6` part is `False`, the condition fails, and the code falls into the `else` branch which resets the streak to 1. The weekday check has no business logic justification — it was a spurious guard that broke Sunday continuations.

**Fix:** Remove `and today.weekday() != 6` from the condition.

```python
# Before
elif days_since_last == 1 and today.weekday() != 6:

# After
elif days_since_last == 1:
```

**Verification:** A user with `last_listened_at` on a Saturday who listens again on Sunday now correctly increments their streak instead of resetting it.

---

### Bug #2 — Friends Listening Now shows events from yesterday

**File:** `services/feed_service.py`

**Root Cause:**  
The recency cutoff was defined as:
```python
RECENT_THRESHOLD = timedelta(hours=24)
cutoff = datetime.now(timezone.utc) - RECENT_THRESHOLD
```
A 24-hour rolling window is not the same as "today." At 9am, the window reaches back to 9am yesterday — so a friend who listened at 11pm the prior night (10 hours ago) would still appear. The feature is described as showing friends who listened **today** (same calendar day), not in the last 24 hours.

**Fix:** Replace the rolling 24-hour window with a cutoff at midnight UTC of the current day.

```python
# Before
cutoff = datetime.now(timezone.utc) - RECENT_THRESHOLD

# After
now = datetime.now(timezone.utc)
cutoff = now.replace(hour=0, minute=0, second=0, microsecond=0)
```

**Verification:** Friends whose last listen was on a previous calendar day no longer appear in the feed, regardless of how many hours ago it was.

---

### Bug #3 — Search returns duplicate songs

**File:** `services/search_service.py`

**Root Cause:**  
The query performed an `outerjoin` to the `song_tags` association table:
```python
db.session.query(Song)
    .outerjoin(song_tags, Song.id == song_tags.c.song_id)
    .filter(...)
```
When a song has N tags, the join produces N rows for that song (one per tag row). Since there is no `DISTINCT` or `group_by`, `SQLAlchemy` returns duplicate `Song` objects — one for each tag relationship. A song with 3 tags appears 3 times. The join is also unnecessary because `Song.tags` is already an eager-loaded relationship (`lazy="subquery"`) defined on the model.

**Fix:** Remove the `outerjoin` entirely.

```python
# Before
db.session.query(Song)
    .outerjoin(song_tags, Song.id == song_tags.c.song_id)
    .filter(...)

# After
db.session.query(Song)
    .filter(...)
```

**Verification:** Searching for "Anthem" now returns each matching song exactly once regardless of how many tags it has.

---

### Bug #4 — No notification when a song is rated

**File:** `services/notification_service.py`

**Root Cause:**  
The `rate_song()` function correctly saves or updates the `Rating` record, but never calls `create_notification()`. Comparing it line-by-line to `add_to_playlist()` — which does call `create_notification()` after saving data — reveals the missing call. The pattern is: save the data, then notify the sharer if the actor isn't the sharer. `rate_song()` does the first step but omits the second entirely.

**Fix:** After committing the rating, add the same notification pattern used in `add_to_playlist()`:

```python
# Added after db.session.commit() in rate_song()
if song.shared_by != user_id:
    create_notification(
        user_id=song.shared_by,
        notification_type="song_rated",
        body=f"{rater.username} rated your song '{song.title}' {score}/5.",
    )
```

**Verification:** After a user rates a song they did not share, `GET /users/<sharer_id>/notifications` returns a new `song_rated` notification.

---

### Bug #5 — Last song in a playlist is always missing

**File:** `services/playlist_service.py`

**Root Cause:**  
`get_playlist_songs()` queries songs ordered by position, then returns:
```python
return [song.to_dict() for song in songs[:-1]]
```
The `[:-1]` slice drops the last element of the list — i.e., the song with the highest `position` value (the most recently added song). This is a simple off-by-one slicing error. Adding a new song appends a new last element, which "frees" the previously last song while hiding the new one — exactly matching the reported behavior.

**Fix:** Remove the `[:-1]` slice.

```python
# Before
return [song.to_dict() for song in songs[:-1]]

# After
return [song.to_dict() for song in songs]
```

**Verification:** `GET /playlists/<id>/songs` now returns all songs including the most recently added one.

---

## Regression Test

A regression test for Bug #5 is in `tests/test_playlists.py`. It creates a playlist, adds multiple songs, and asserts that every song — including the last one added — is present in the response from `get_playlist_songs()`.

---

## AI Tool Disclosure

GitHub Copilot was used to:
- Read and summarize the service files during the codebase orientation phase (file summary prompting pattern).
- Trace the call chain from `POST /songs/<id>/rate` through `notification_service.rate_song()` to confirm the missing `create_notification()` call (Bug #4).

All bug identification was done by reading the actual code. AI assistance helped navigate unfamiliar code faster but did not guess the root causes — those were confirmed by direct code inspection.
