# Mixtape Bug Hunt — Submission Doc

---

## AI Usage

### How I used AI tools in this project

**Codebase orientation (Milestone 1)**  
After reading README.md, I used GitHub Copilot to accelerate the orientation phase. I pasted each service file individually and asked: *"What is this module responsible for? What are its main functions and what does each one do?"* This was genuinely useful for building a mental model faster than reading every docstring in sequence. The summaries were accurate — the service files are small and well-named, so there wasn't much room for the AI to hallucinate.

I also asked Copilot to trace the call chain for "user rates a song" end-to-end: *"Given these files, trace how POST /songs/<id>/rate reaches the database — which functions are called and in what order?"* The trace it produced (`routes/songs.py` → `notification_service.rate_song()` → `db.session.commit()`) was correct and matched what I found by reading the code myself. This confirmed my mental model before I looked at any bugs.

**Bug identification**  
I did not ask AI to find the bugs. I read each service file directly and identified the root cause through code inspection. This was the right call — the bugs are in specific lines, and asking an AI to "find the bug" without already knowing which file and function to look at just produces confident-sounding guesses. In practice, all five bugs were visible within the first read of the relevant function.

**Understanding edge cases (Bug #1)**  
After spotting `today.weekday() != 6` in the streak logic, I asked: *"What does Python's `datetime.weekday()` return for each day of the week?"* The AI confirmed Monday=0 through Sunday=6, and also pointed out the difference between `weekday()` (Monday=0) and `isoweekday()` (Monday=1, Sunday=7). This saved me from looking it up in docs. I verified the answer myself before using it in the fix.

**Comparing two code paths (Bug #4)**  
After I had already identified that `rate_song()` was missing a notification call, I pasted both `rate_song()` and `add_to_playlist()` and asked: *"What's the structural difference between these two functions?"* The AI correctly identified that `add_to_playlist()` calls `create_notification()` and `rate_song()` does not. This was a confirmation, not a discovery — I had already seen the omission before asking. The AI was useful for articulating the pattern cleanly in the RCA.

**Where AI was not useful**  
For Bug #2, I asked: *"Could RECENT_THRESHOLD = timedelta(hours=24) cause any edge cases?"* before I had traced the code fully. The AI gave a generic answer about timezone handling rather than identifying the rolling-window-vs-calendar-day issue. I found the actual root cause by reading the code and reasoning through the 9am scenario myself. This confirmed the project hint: AI is better at explaining code you've already found than at diagnosing bugs you haven't read yet.

**For Bug #3**, I asked about SQLAlchemy's behavior with `outerjoin` on a one-to-many relationship. The AI explained that the join multiplies rows and that SQLAlchemy 2.0's identity map deduplicates at the ORM level. This was accurate and helped me explain the nuance in the RCA (the raw SQL produces 3 rows, but the ORM hides it in version 2.0).

### Summary

| Phase | AI used? | What for | Verified independently? |
|-------|----------|----------|------------------------|
| Orientation | Yes | File summaries, call chain trace | Yes — read all files directly |
| Bug identification | No | — | Read code directly |
| weekday() semantics | Yes | Confirm Monday=0, Sunday=6 | Yes — checked docs |
| Bug #4 pattern comparison | Yes | Articulate missing call | Yes — already found it manually |
| Bug #2 diagnosis | Attempted | AI gave wrong direction | Found root cause by reading code |
| Bug #3 SQLAlchemy behavior | Yes | Explain identity map deduplication | Yes — verified with raw SQL |

---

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

**How I reproduced it:**  
The bug is conditional — it only triggers when TODAY is a Sunday (Python `weekday() == 6`). I couldn't hit it by simply calling the API on today's date (Monday July 7). Instead I reproduced it by simulating the exact datetime conditions in a Python script:

```python
saturday = datetime(2026, 7, 4, 20, 0, tzinfo=timezone.utc)  # Saturday
sunday   = datetime(2026, 7, 5,  9, 0, tzinfo=timezone.utc)  # Sunday (next day)

today     = sunday.date()       # weekday() == 6
last_date = saturday.date()
days_since_last = (today - last_date).days  # == 1
```

With `days_since_last == 1` and `today.weekday() == 6` (Sunday), the condition `elif days_since_last == 1 and today.weekday() != 6` evaluates to `False`, so the code falls into the `else` branch and resets the streak to 1. The existing test `test_streak_increments_on_sunday` in `tests/test_streaks.py` also confirms the failure before the fix was applied.

**How I found the root cause:**  
The issue report named Sunday as the trigger day, so I started at `services/streak_service.py` (called out in the README issue table). I read `record_listening_event()` first — it just creates the event and calls `update_listening_streak()`. I read `update_listening_streak()` top to bottom. The three branches were obvious: same day → no-op, consecutive day → increment, skip → reset. The second branch immediately caught my eye: `days_since_last == 1 and today.weekday() != 6`. The `days_since_last == 1` part is correct. The `today.weekday() != 6` part was the anomaly — nothing in the spec mentions weekdays. I looked up Python's `weekday()` convention: Monday=0, Sunday=6. That confirmed the guard was silently blocking all Sunday increments. No AI was needed to find this; reading the single function was sufficient.

**Root Cause:**  
In `update_listening_streak()`, the condition for incrementing the streak was:
```python
elif days_since_last == 1 and today.weekday() != 6:
```
`today.weekday() == 6` means today is Sunday. So if a user listens on Sunday (even after listening on Saturday), the `and today.weekday() != 6` part is `False`, the condition fails, and the code falls into the `else` branch which resets the streak to 1. The weekday check has no business logic justification — it was a spurious guard that broke Sunday continuations.

**Fix and side-effect check:** Remove `and today.weekday() != 6` from the condition.

```python
# Before
elif days_since_last == 1 and today.weekday() != 6:

# After
elif days_since_last == 1:
```

Side-effect check: the three other branches (`days_since_last == 0` no-op, `days_since_last > 1` reset) are untouched. The fix cannot cause a streak to increment when it shouldn't, because it only relaxes the condition for the `== 1` branch — it doesn't change what "consecutive day" means. Tests `test_streak_starts_at_1_for_new_user`, `test_streak_does_not_double_count_same_day`, and `test_streak_resets_after_skipped_day` all still pass.

---

### Bug #2 — Friends Listening Now shows events from yesterday

**File:** `services/feed_service.py`

**How I reproduced it:**  
The bug is time-of-day dependent. I reproduced it by simulating the exact scenario from the issue report — it is Monday morning at 9am and a friend last listened Sunday at 11pm (10 hours ago):

```python
now             = datetime(2026, 7, 6,  9,  0, tzinfo=timezone.utc)  # Monday 9am
friend_listened = datetime(2026, 7, 5, 23,  0, tzinfo=timezone.utc)  # Sunday 11pm

cutoff_24h      = now - timedelta(hours=24)  # Sunday 9am
in_24h_window   = friend_listened >= cutoff_24h  # True  ← yesterday shown as "now"
```

The 24h cutoff on Monday at 9am reaches back to Sunday at 9am. The friend listened at 11pm Sunday — which is 10 hours after the cutoff, so they pass the filter and appear as "listening now." The seed data includes a `ListeningEvent` at `now - timedelta(hours=10)` for darius, which is exactly this scenario. Running the script confirmed: `BUGGY (24h window): friend appears in feed? True`.

**How I found the root cause:**  
The issue title mentioned "Friends Listening Now," so I opened `routes/feed.py` and found `GET /feed/<id>/listening-now` calls `feed_service.get_friends_listening_now()`. I opened `services/feed_service.py` and read `get_friends_listening_now()`. The function filters `ListeningEvent` rows using `ListeningEvent.listened_at >= cutoff`. I looked at how `cutoff` was computed: `cutoff = datetime.now(timezone.utc) - RECENT_THRESHOLD`, where `RECENT_THRESHOLD = timedelta(hours=24)`. That immediately explained the bug — "today" and "last 24 hours" are different things. At 9am Monday, 24h ago is 9am Sunday; anything after that (including 11pm Sunday) passes the filter even though it's a different calendar day. The fix was apparent the moment I understood what the cutoff was computing.

**Root Cause:**  
The recency cutoff was defined as:
```python
RECENT_THRESHOLD = timedelta(hours=24)
cutoff = datetime.now(timezone.utc) - RECENT_THRESHOLD
```
A 24-hour rolling window is not the same as "today." At 9am, the window reaches back to 9am yesterday — so a friend who listened at 11pm the prior night (10 hours ago) would still appear. The feature is described as showing friends who listened **today** (same calendar day), not in the last 24 hours.

**Fix and side-effect check:** Replace the rolling 24-hour window with a cutoff at midnight UTC of the current day.

```python
# Before
cutoff = datetime.now(timezone.utc) - RECENT_THRESHOLD

# After
now = datetime.now(timezone.utc)
cutoff = now.replace(hour=0, minute=0, second=0, microsecond=0)
```

Side-effect check: `get_activity_feed()` (the general activity feed) is a separate function and does not use `RECENT_THRESHOLD` — it returns events without any recency filter, so it is unaffected. The deduplication logic (one entry per friend) and the sort order (most recent first) inside `get_friends_listening_now()` are unchanged. Boundary condition verified: a friend who listened at 11:59pm today still appears; one who listened at 11:59pm yesterday does not.

---

### Bug #3 — Search returns duplicate songs

**File:** `services/search_service.py`

**How I reproduced it:**  
The condition that triggers duplicates is a song with multiple tags. "Crown Heights Anthem" has 3 tags (rap, hip-hop, boom bap) in the seed data. I queried the raw SQL to confirm the join produces 3 rows:

```sql
SELECT s.id, s.title, st.tag_id
FROM song s
LEFT JOIN song_tags st ON s.id = st.song_id
WHERE s.title LIKE '%Anthem%'
-- Returns 3 rows: one per tag
```

**SQLAlchemy 2.0 note:** When running `db.session.query(Song).outerjoin(song_tags, ...).all()`, SQLAlchemy 2.0's identity map merges the 3 SQL rows into 1 Python object, so `len(results) == 1` at the ORM level. The symptom described in the issue (3 JSON duplicates in the API response) likely manifested on an earlier SQLAlchemy version that did not deduplicate. The outerjoin is still incorrect — it joins a table not needed for filtering and produces extra rows that the identity map hides rather than prevents. The fix removes the unnecessary join entirely.

**How I found the root cause:**  
The issue said certain songs appear multiple times in search results. I opened `routes/songs.py` → `GET /songs/search` calls `search_service.search_songs()`. I opened `services/search_service.py` and read `search_songs()`. The function builds a `db.session.query(Song)` with an `.outerjoin(song_tags, Song.id == song_tags.c.song_id)`. That join is what stood out: the filter only checks `Song.title` and `Song.artist` — the `song_tags` table isn't used in the `WHERE` clause at all. A join to a one-to-many table without deduplication multiplies rows. I confirmed by looking at `models.py`: `Song.tags` is already a `lazy="subquery"` relationship, so joining `song_tags` manually is completely redundant. I ran the raw SQL directly to verify the join produced 3 rows for Crown Heights Anthem (which has 3 tags), confirming the cause.

**Root Cause:**  
The query performed an `outerjoin` to the `song_tags` association table:
```python
db.session.query(Song)
    .outerjoin(song_tags, Song.id == song_tags.c.song_id)
    .filter(...)
```
When a song has N tags, the join produces N rows for that song (one per tag row). Since there is no `DISTINCT` or `group_by`, `SQLAlchemy` returns duplicate `Song` objects — one for each tag relationship. A song with 3 tags appears 3 times. The join is also unnecessary because `Song.tags` is already an eager-loaded relationship (`lazy="subquery"`) defined on the model.

**Fix and side-effect check:** Remove the `outerjoin` entirely.

```python
# Before
db.session.query(Song)
    .outerjoin(song_tags, Song.id == song_tags.c.song_id)
    .filter(...)

# After
db.session.query(Song)
    .filter(...)
```

Side-effect check: the `tags` field in each returned song dict comes from `Song.to_dict()`, which uses the `Song.tags` relationship (loaded via `lazy="subquery"` independently of this query). Removing the join has no effect on tag data in the response. Searching for songs with 0 tags, 1 tag, and 3 tags all return correct results. The `get_song()` helper is a separate code path and is unaffected.

---

### Bug #4 — No notification when a song is rated

**File:** `services/notification_service.py`

**How I reproduced it:**  
I reproduced this via the live API using seed data:

1. Checked simone's notifications before: `GET /users/28c18c9d.../notifications` → 0 notifications.
2. Had kenji rate simone's song: `POST /songs/<harlem-renaissance-id>/rate` `{"user_id": "<kenji-id>", "score": 5}` → HTTP 201, rating saved.
3. Checked simone's notifications after: still 0.

The rating was persisted correctly (returned in the response), but no notification appeared. I also confirmed by reading `notification_service.py` side-by-side: `add_to_playlist()` calls `create_notification()` after saving, `rate_song()` does not — the call is simply absent.

**How I found the root cause:**  
The issue said ratings never produce notifications but playlist-adds do. That contrast told me to look at both code paths and compare them. I opened `routes/songs.py` → `POST /songs/<id>/rate` calls `notification_service.rate_song()`. I opened `services/notification_service.py` and read both `add_to_playlist()` and `rate_song()` back to back. `add_to_playlist()` structure: validate inputs → save to DB → `if song.shared_by != added_by_user_id: create_notification(...)`. `rate_song()` structure: validate score → validate song and user → upsert Rating → `db.session.commit()` → `return rating`. The `create_notification()` call was simply not there. No guessing required — reading the two functions side by side made the omission obvious in under two minutes.

**Root Cause:**  
The `rate_song()` function correctly saves or updates the `Rating` record, but never calls `create_notification()`. Comparing it line-by-line to `add_to_playlist()` — which does call `create_notification()` after saving data — reveals the missing call. The pattern is: save the data, then notify the sharer if the actor isn't the sharer. `rate_song()` does the first step but omits the second entirely.

**Fix and side-effect check:** After committing the rating, add the same notification pattern used in `add_to_playlist()`.

```python
# Added after db.session.commit() in rate_song()
if song.shared_by != user_id:
    create_notification(
        user_id=song.shared_by,
        notification_type="song_rated",
        body=f"{rater.username} rated your song '{song.title}' {score}/5.",
    )
```

Side-effect check: the `if song.shared_by != user_id` guard ensures a user rating their own song does not generate a self-notification (same guard pattern used in `add_to_playlist()`). The rating upsert logic (existing rating update vs. new rating insert) is untouched. The `create_notification()` call uses its own `db.session.commit()` internally, so it does not interfere with the already-committed rating. Verified live: `GET /users/<simone-id>/notifications` after kenji rates simone's song returns a `song_rated` notification.

---

### Bug #5 — Last song in a playlist is always missing

**File:** `services/playlist_service.py`

**How I reproduced it:**  
Using the seeded "Friday Energy" playlist which has 7 songs (positions 1–7):

```
GET /playlists/c9ddbdb3-755d-4b89-9f5f-f8a8d065a6d9/songs
```

With the buggy `songs[:-1]` slice, the response returns `"count": 6` and omits "Harlem Renaissance" (position 7). I also demonstrated it directly in Python:

```python
songs_in_order = [...]  # 7 songs from DB
buggy_result = songs_in_order[:-1]  # 6 songs — 'Harlem Renaissance' missing
```

The self-reinforcing pattern from the issue report is explained by the slice: every new song becomes the last element and gets dropped, while the previously-dropped song reappears as second-to-last. After the fix, `GET /playlists/.../songs` returns `"count": 7` with all songs confirmed live via the running API.

**How I found the root cause:**  
The issue said the last song is always missing. I opened `routes/playlists.py` → `GET /playlists/<id>/songs` calls `playlist_service.get_playlist_songs()`. I opened `services/playlist_service.py` and read `get_playlist_songs()`. The function queries songs ordered by `playlist_entries.c.position` (ascending) — correct. Then the return line: `return [song.to_dict() for song in songs[:-1]]`. The `[:-1]` slice was immediately visible and obviously wrong. Python's `[:-1]` returns all elements except the last one. The docstring even says "This function returns all songs in the playlist" — which contradicts the `[:-1]` in the implementation. No further investigation was needed.

**Root Cause:**  
`get_playlist_songs()` queries songs ordered by position, then returns:
```python
return [song.to_dict() for song in songs[:-1]]
```
The `[:-1]` slice drops the last element of the list — i.e., the song with the highest `position` value (the most recently added song). This is a simple off-by-one slicing error. Adding a new song appends a new last element, which "frees" the previously last song while hiding the new one — exactly matching the reported behavior.

**Fix and side-effect check:** Remove the `[:-1]` slice.

```python
# Before
return [song.to_dict() for song in songs[:-1]]

# After
return [song.to_dict() for song in songs]
```

Side-effect check: the query, ordering, and `to_dict()` calls are all unchanged — the only difference is that the last element is no longer dropped. An empty playlist (0 songs) returns `[]` in both the buggy and fixed versions, so there is no empty-list edge case to worry about. Boundary conditions verified: a single-song playlist now correctly returns 1 song (was returning 0), and the ordering is still ascending by `position`. Confirmed via `GET /playlists/friday-energy/songs` → `"count": 7` post-fix.

---

## Regression Tests

Three tests in the repo would have caught bugs before they were introduced. All three are in the test suite and pass against the fixed code.

---

### `test_last_added_song_is_included` — [tests/test_playlists.py](tests/test_playlists.py) — catches Bug #5

**What it verifies:** Creates a playlist seeded with 5 songs. Adds a 6th song at position 6. Calls `get_playlist_songs()` and asserts that `"Newest Track"` is in the returned titles and that `len(songs) == 6`.

**Why it would have failed against the buggy code:** The buggy code returns `songs[:-1]`, which always drops the last element. With 6 songs in the DB, it returns 5. `"Newest Track"` (position 6, the last one added) would be missing from `titles`, and `len(songs)` would be 5 — both assertions would fail.

**Why this is a useful regression test:** It directly encodes the user-reported behavior: "the most recently added song never shows up." Any future change to `get_playlist_songs()` that reintroduces off-by-one slicing would be caught immediately.

The companion test `test_playlist_returns_all_songs` also catches this: it seeds 5 songs and asserts `len(songs) == 5`. With `[:-1]`, it returns 4 and the assertion fails.

---

### `test_streak_increments_on_sunday` — [tests/test_streaks.py](tests/test_streaks.py) — catches Bug #1

**What it verifies:** Calls `update_listening_streak()` with a Saturday datetime (sets streak to 1), then calls it again with a Sunday datetime. Asserts `u.listening_streak == 2`.

**Why it would have failed against the buggy code:** The buggy condition `elif days_since_last == 1 and today.weekday() != 6` is `False` when `today` is a Sunday (`weekday() == 6`), so the streak falls into the `else` branch and resets to 1. The assertion `u.listening_streak == 2` would fail — it would be `1` instead.

**Why this is a useful regression test:** It pins the exact day-of-week edge case. Any future edit to the streak increment condition that reintroduces a weekday guard (or uses the wrong weekday constant) would be caught.

---

### `test_search_no_duplicates_multi_tag_song` — [tests/test_search.py](tests/test_search.py) — catches Bug #3

**What it verifies:** Seeds a song ("Crown Heights Anthem") with 3 tags. Calls `search_songs("Crown Heights")`. Asserts that exactly 1 result matches — `len(matching) == 1`.

**Why it would have failed against the buggy code:** The buggy `outerjoin` on `song_tags` produces N SQL rows for a song with N tags. In SQLAlchemy versions that don't deduplicate at the ORM level, `search_songs()` would return 3 identical dicts. `len(matching)` would be 3 and the assertion `== 1` would fail. (In SQLAlchemy 2.0 specifically, the identity map prevents the duplication at the Python object level, so this test passes even on the buggy code in the current environment — see RCA #3 note.)


