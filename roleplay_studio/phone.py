"""Host-owned phone threads and recipient membership history.

Phone membership never changes physical attendance. Every message is still an
ordinary session journal event dispatched by WorldMemory to its actual audience.
"""
from __future__ import annotations

import json
import re
import time
import uuid

from . import PLAYER_ID
from .roster import ROSTER, get_character


PHONE_SCHEMA = """
CREATE TABLE IF NOT EXISTS phone_threads(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS phone_memberships(
    thread_id TEXT NOT NULL REFERENCES phone_threads(id),
    actor TEXT NOT NULL, joined_seq INTEGER NOT NULL, left_seq INTEGER,
    PRIMARY KEY(thread_id, actor, joined_seq),
    CHECK(left_seq IS NULL OR left_seq > joined_seq)
);
CREATE UNIQUE INDEX IF NOT EXISTS phone_active_membership
    ON phone_memberships(thread_id, actor) WHERE left_seq IS NULL;
"""

MAX_GROUP_MEMBERS = 12
ONLINE_ACTIVITY_SECONDS = 120


def _npc(actor):
    if not isinstance(actor, str) or actor not in ROSTER or actor == PLAYER_ID:
        raise ValueError("Choose a character from the phone contact directory")
    return actor


def direct_thread(actor):
    return "dm:" + _npc(actor)


def _thread_id(value):
    if not isinstance(value, str):
        raise ValueError("Select a phone thread")
    if value.startswith("dm:"):
        return direct_thread(value[3:])
    if not re.fullmatch(r"grp-[a-f0-9]{32}", value):
        raise ValueError("Unknown phone thread")
    return value


def thread_room(thread_id):
    return "Phone:" + _thread_id(thread_id)


def _group_name(name):
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
        raise ValueError("Group name must contain 1–80 characters")
    if any(ord(character) < 32 for character in name):
        raise ValueError("Group name must be a single line")
    return name.strip()


def _group_members(members):
    if not isinstance(members, (list, tuple)):
        raise ValueError("Choose members from your phone contacts")
    selected = list(dict.fromkeys([PLAYER_ID, *(_npc(actor) for actor in members if actor != PLAYER_ID)]))
    if not 2 <= len(selected) <= MAX_GROUP_MEMBERS:
        raise ValueError(f"A phone group must have 2–{MAX_GROUP_MEMBERS} members including you")
    return selected


def _active_members(session, thread_id):
    rows = session.db.execute(
        """SELECT actor FROM phone_memberships
           WHERE thread_id=? AND left_seq IS NULL ORDER BY joined_seq, actor""",
        (thread_id,),
    )
    actors = [row["actor"] for row in rows]
    if PLAYER_ID not in actors:
        raise ValueError("You are not a member of this phone group")
    return [PLAYER_ID, *(actor for actor in actors if actor != PLAYER_ID)]


def _group(session, thread_id):
    row = session.db.execute("SELECT id,name FROM phone_threads WHERE id=?", (thread_id,)).fetchone()
    if row is None:
        raise ValueError("Unknown phone group")
    return {"id": row["id"], "name": row["name"], "members": _active_members(session, thread_id), "kind": "group"}


def _route_pending(session, thread_id):
    """Recover a committed membership notice before sending in this thread."""
    rows = session.db.execute(
        """SELECT event_key,text,audience,room FROM events
           WHERE room=? AND kind='phone_system' AND routed=0 ORDER BY seq""",
        (thread_room(thread_id),),
    ).fetchall()
    for row in rows:
        session._event(row["event_key"], None, PLAYER_ID, "phone_system", row["text"],
                       json.loads(row["audience"]), row["room"])


def thread_members(session, thread_id):
    """Return a current trusted audience, including the player and only members."""
    thread_id = _thread_id(thread_id)
    with session.lock:
        if thread_id.startswith("dm:"):
            actor = thread_id[3:]
            session._enroll_actor(actor)
            return [PLAYER_ID, actor]
        _route_pending(session, thread_id)
        return _group(session, thread_id)["members"]


def _name_list(actors):
    return ", ".join(get_character(actor).name for actor in actors)


def _stage_notice(session, thread_id, text, audience):
    """Stage the event in the same local transaction as membership intervals.

    The normal Session event router subsequently delivers this durable event
    to MASM. If interrupted, Session restores its unchanged audience from the
    pending journal row rather than rebuilding it from newer memberships.
    """
    key = "phone-system:" + uuid.uuid4().hex
    room = thread_room(thread_id)
    encoded = json.dumps(audience, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    cursor = session.db.execute(
        """INSERT INTO events(event_key,turn_key,actor,kind,text,audience,room,stamp)
           VALUES(?,NULL,?,'phone_system',?,?,?,?)""",
        (key, PLAYER_ID, text, encoded, room, time.time()),
    )
    return int(cursor.lastrowid), key, room


def create_group(session, name, members):
    name = _group_name(name)
    audience = _group_members(members)
    thread_id = "grp-" + uuid.uuid4().hex
    with session.lock:
        for actor in audience[1:]:
            session._enroll_actor(actor)
        text = f"Created phone group {name}. Members: {_name_list(audience)}."
        session.db.execute("BEGIN IMMEDIATE")
        try:
            session.db.execute("INSERT INTO phone_threads VALUES(?,?,?)", (thread_id, name, time.time()))
            seq, key, room = _stage_notice(session, thread_id, text, audience)
            session.db.executemany(
                "INSERT INTO phone_memberships(thread_id,actor,joined_seq) VALUES(?,?,?)",
                [(thread_id, actor, seq) for actor in audience],
            )
            session.db.execute("COMMIT")
        except BaseException:
            session.db.execute("ROLLBACK")
            raise
        session._event(key, None, PLAYER_ID, "phone_system", text, audience, room)
        return _group(session, thread_id)


def update_group(session, thread_id, name=None, members=None):
    thread_id = _thread_id(thread_id)
    if not thread_id.startswith("grp-"):
        raise ValueError("Direct conversations do not have editable membership")
    with session.lock:
        _route_pending(session, thread_id)
        previous = _group(session, thread_id)
        old_members = previous["members"]
        desired = old_members if members is None else _group_members(members)
        desired_name = previous["name"] if name is None else _group_name(name)
        added = [actor for actor in desired if actor not in old_members]
        removed = [actor for actor in old_members if actor not in desired]
        if not added and not removed and desired_name == previous["name"]:
            return previous
        for actor in added:
            session._enroll_actor(actor)
        # Changed membership is itself observable to both departing and added
        # members; this does not grant either group access to any other events.
        audience = list(dict.fromkeys([*old_members, *desired]))
        notices = [f"Updated phone group {previous['name']}."]
        if desired_name != previous["name"]:
            notices.append(f"Renamed to {desired_name}.")
        if added:
            notices.append(f"Added: {_name_list(added)}.")
        if removed:
            notices.append(f"Removed: {_name_list(removed)}.")
        notices.append(f"Current members: {_name_list(desired)}.")
        text = " ".join(notices)
        session.db.execute("BEGIN IMMEDIATE")
        try:
            seq, key, room = _stage_notice(session, thread_id, text, audience)
            session.db.execute("UPDATE phone_threads SET name=? WHERE id=?", (desired_name, thread_id))
            session.db.executemany(
                """UPDATE phone_memberships SET left_seq=?
                   WHERE thread_id=? AND actor=? AND left_seq IS NULL""",
                [(seq, thread_id, actor) for actor in removed],
            )
            session.db.executemany(
                "INSERT INTO phone_memberships(thread_id,actor,joined_seq) VALUES(?,?,?)",
                [(thread_id, actor, seq) for actor in added],
            )
            session.db.execute("COMMIT")
        except BaseException:
            session.db.execute("ROLLBACK")
            raise
        session._event(key, None, PLAYER_ID, "phone_system", text, audience, room)
        return _group(session, thread_id)


def _event_thread(event):
    if event["kind"] not in ("message", "phone_system"):
        return None
    room = event["room"]
    if room.startswith("Phone:"):
        try:
            return _thread_id(room[6:])
        except ValueError:
            return None
    if event["kind"] == "message" and room == "Direct messages":
        # Compatibility with early journals where a DM carried only its
        # actual two-participant audience rather than a stable thread ID.
        others = [actor for actor in event["audience"] if actor != PLAYER_ID]
        if PLAYER_ID in event["audience"] and len(others) == 1:
            return direct_thread(others[0])
    return None


def phone_info(session):
    """Project only player-visible messages and acquired presence knowledge."""
    with session.lock:
        scene = session.scene
        here = set(scene["present"]) if scene else set()
        known = {row["actor"]: row["location"] for row in
                 session.db.execute("SELECT actor,location FROM player_location_knowledge")}
        enrolled = {row["actor"] for row in session.db.execute("SELECT actor FROM npc_locations")}
        history = session.history()
        recent_cutoff = time.time() - ONLINE_ACTIVITY_SECONDS
        active_now = {event["actor"] for event in history if event["timestamp"] >= recent_cutoff
                      and event["actor"] != PLAYER_ID and event["kind"] != "scene"}
        contacts = []
        for actor in ROSTER:
            if actor == PLAYER_ID:
                continue
            location = scene["location"] if actor in here else known.get(actor)
            location_known = bool(location and location not in ("?", "Elsewhere on campus"))
            contacts.append({"id": actor, "location": location if location_known else "?",
                             "location_known": location_known, "online": actor in here or actor in active_now,
                             "here": actor in here, "enrolled": actor in enrolled})

        messages = []
        last_event = {}
        for event in history:
            thread_id = _event_thread(event)
            if thread_id:
                messages.append({**event, "thread_id": thread_id})
                last_event[thread_id] = event["id"]

        threads = []
        for thread_id in last_event:
            if thread_id.startswith("dm:"):
                actor = thread_id[3:]
                threads.append({"id": thread_id, "name": get_character(actor).name,
                                "members": [PLAYER_ID, actor], "kind": "direct"})
        rows = session.db.execute(
            """SELECT t.id FROM phone_threads t JOIN phone_memberships m ON m.thread_id=t.id
               WHERE m.actor=? AND m.left_seq IS NULL ORDER BY t.created_at DESC""",
            (PLAYER_ID,),
        ).fetchall()
        threads.extend(_group(session, row["id"]) for row in rows)
        threads.sort(key=lambda thread: last_event.get(thread["id"], -1), reverse=True)
        return {"contacts": contacts, "threads": threads, "messages": messages}
