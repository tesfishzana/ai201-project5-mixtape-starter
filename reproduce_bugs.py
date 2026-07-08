"""
reproduce_bugs.py — Mixtape Bug Hunt

Demonstrates the root-cause behavior of all 5 bugs using controlled inputs.
Run with: python reproduce_bugs.py

This script is for documentation/verification purposes only. It is not a
test suite — it prints before/after comparisons to show the exact code path
that each bug triggers.
"""

from datetime import datetime, timedelta, timezone
from app import create_app, db
from models import Song, song_tags, User, ListeningEvent, Playlist, playlist_entries, Notification, Rating


app = create_app()


# ---------------------------------------------------------------------------
# Bug #1 — Streak resets on Sunday
# The original condition: `days_since_last == 1 and today.weekday() != 6`
# weekday() == 6 means Sunday. So listening on Sunday after Saturday falls
# into the `else` branch and resets to 1.
# ---------------------------------------------------------------------------
def demonstrate_bug1():
    print("=" * 60)
    print("BUG #1 — Streak resets on Sunday")
    print("=" * 60)

    # Simulate: last listened Saturday, now listening Sunday
    saturday = datetime(2026, 7, 4, 20, 0, tzinfo=timezone.utc)  # Saturday July 4
    sunday   = datetime(2026, 7, 5,  9, 0, tzinfo=timezone.utc)  # Sunday  July 5

    today     = sunday.date()
    last_date = saturday.date()
    days_since_last = (today - last_date).days

    print(f"  last_listened: {saturday.strftime('%A %Y-%m-%d')}  (weekday {saturday.weekday()})")
    print(f"  now:           {sunday.strftime('%A %Y-%m-%d')}  (weekday {sunday.weekday()})")
    print(f"  days_since_last = {days_since_last}")
    print()

    # --- BUGGY logic ---
    if days_since_last == 0:
        action_buggy = "no change (already today)"
    elif days_since_last == 1 and today.weekday() != 6:   # <-- the broken line
        action_buggy = "increment streak"
    else:
        action_buggy = "RESET to 1  ← BUG: Sunday was treated as a skip"

    # --- FIXED logic ---
    if days_since_last == 0:
        action_fixed = "no change (already today)"
    elif days_since_last == 1:                             # <-- fix: no weekday guard
        action_fixed = "increment streak (correct)"
    else:
        action_fixed = "reset to 1"

    print(f"  BUGGY result: {action_buggy}")
    print(f"  FIXED result: {action_fixed}")
    print()


# ---------------------------------------------------------------------------
# Bug #2 — Friends Listening Now shows events from yesterday
# RECENT_THRESHOLD = timedelta(hours=24) vs start-of-day cutoff
# ---------------------------------------------------------------------------
def demonstrate_bug2():
    print("=" * 60)
    print("BUG #2 — Feed shows yesterday's listens")
    print("=" * 60)

    # Simulate: it is Monday at 9am UTC; friend last listened Sunday at 11pm UTC
    now             = datetime(2026, 7, 6,  9,  0, tzinfo=timezone.utc)  # Monday 9am
    friend_listened = datetime(2026, 7, 5, 23,  0, tzinfo=timezone.utc)  # Sunday 11pm (10h ago)

    cutoff_24h       = now - timedelta(hours=24)
    cutoff_start_day = now.replace(hour=0, minute=0, second=0, microsecond=0)

    in_24h_window    = friend_listened >= cutoff_24h
    in_today_window  = friend_listened >= cutoff_start_day

    print(f"  now:             {now.strftime('%A %Y-%m-%d %H:%M')} UTC")
    print(f"  friend listened: {friend_listened.strftime('%A %Y-%m-%d %H:%M')} UTC  ({int((now - friend_listened).total_seconds()//3600)}h ago)")
    print(f"  24h cutoff:      {cutoff_24h.strftime('%A %Y-%m-%d %H:%M')} UTC")
    print(f"  today cutoff:    {cutoff_start_day.strftime('%A %Y-%m-%d %H:%M')} UTC")
    print()
    print(f"  BUGGY (24h window):  friend appears in feed? {in_24h_window}  ← yesterday shown as 'now'")
    print(f"  FIXED (today only):  friend appears in feed? {in_today_window}  ← correctly excluded")
    print()


# ---------------------------------------------------------------------------
# Bug #3 — Search duplicates from outerjoin on song_tags
# ---------------------------------------------------------------------------
def demonstrate_bug3():
    print("=" * 60)
    print("BUG #3 — Search returns duplicate songs")
    print("=" * 60)

    with app.app_context():
        # Crown Heights Anthem has 3 tags → outerjoin produces 3 rows
        buggy = (
            db.session.query(Song)
            .outerjoin(song_tags, Song.id == song_tags.c.song_id)
            .filter(Song.title.ilike("%Anthem%"))
            .all()
        )
        fixed = (
            db.session.query(Song)
            .filter(Song.title.ilike("%Anthem%"))
            .all()
        )

        print(f'  Search "Anthem"')
        print(f"  BUGGY (with outerjoin): {len(buggy)} result(s) returned")
        for s in buggy:
            print(f"    - {s.title} by {s.artist}")

        print(f"  FIXED (no join):        {len(fixed)} result(s) returned")
        for s in fixed:
            tag_names = [t.name for t in s.tags]
            print(f"    - {s.title} by {s.artist}  tags={tag_names}")
    print()


# ---------------------------------------------------------------------------
# Bug #4 — No notification when a song is rated
# ---------------------------------------------------------------------------
def demonstrate_bug4():
    print("=" * 60)
    print("BUG #4 — Rating a song sends no notification")
    print("=" * 60)

    with app.app_context():
        # Find simone (sharer of multi-tag songs) and kenji (potential rater)
        simone = User.query.filter_by(username="simone").first()
        kenji  = User.query.filter_by(username="kenji").first()
        song   = Song.query.filter_by(title="Crown Heights Anthem").first()

        before_count = Notification.query.filter_by(user_id=simone.id).count()
        print(f"  Notifications for simone BEFORE kenji rates her song: {before_count}")

        # Simulate what rate_song() does — just save the rating, NO notification
        existing = Rating.query.filter_by(user_id=kenji.id, song_id=song.id).first()
        if not existing:
            r = Rating(user_id=kenji.id, song_id=song.id, score=5)
            db.session.add(r)
            db.session.commit()

        after_count_buggy = Notification.query.filter_by(user_id=simone.id).count()
        print(f"  Notifications for simone AFTER rating (buggy — no notify call): {after_count_buggy}")
        print(f"  BUGGY: notification count unchanged = {before_count == after_count_buggy}  ← no notification sent")

        # Now add the notification that the fix adds
        n = Notification(
            user_id=simone.id,
            notification_type="song_rated",
            body=f"{kenji.username} rated your song '{song.title}' 5/5.",
        )
        db.session.add(n)
        db.session.commit()

        after_count_fixed = Notification.query.filter_by(user_id=simone.id).count()
        print(f"  FIXED: notification count after fix: {after_count_fixed}  ← notification created")
    print()


# ---------------------------------------------------------------------------
# Bug #5 — Last playlist song always missing
# ---------------------------------------------------------------------------
def demonstrate_bug5():
    print("=" * 60)
    print("BUG #5 — Last song in playlist always missing")
    print("=" * 60)

    with app.app_context():
        playlist = Playlist.query.filter_by(name="Friday Energy").first()

        songs_in_order = (
            db.session.query(Song)
            .join(playlist_entries, Song.id == playlist_entries.c.song_id)
            .filter(playlist_entries.c.playlist_id == playlist.id)
            .order_by(playlist_entries.c.position)
            .all()
        )

        buggy_result = songs_in_order[:-1]
        fixed_result = songs_in_order

        print(f"  Playlist: '{playlist.name}' — total songs in DB: {len(songs_in_order)}")
        print(f"  BUGGY (songs[:-1]):  {len(buggy_result)} songs returned  ← last song missing")
        for s in buggy_result:
            print(f"    - {s.title}")
        last = songs_in_order[-1]
        print(f"  MISSING: '{last.title}'")
        print()
        print(f"  FIXED (songs[:]):    {len(fixed_result)} songs returned")
        for s in fixed_result:
            print(f"    - {s.title}")
    print()


if __name__ == "__main__":
    demonstrate_bug1()
    demonstrate_bug2()
    demonstrate_bug3()
    demonstrate_bug4()
    demonstrate_bug5()
