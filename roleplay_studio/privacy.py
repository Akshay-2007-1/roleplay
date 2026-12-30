"""Recipient provenance and explicit information-sharing review.

Every source is first resolved through the acting owner's MASM view. The
trusted room journal supplies only the receipt metadata for those sources.
"""
import json
import re
import time

from .provider import ProviderError
from .campus import own_location_disclosed


MARKER=re.compile(r"(?i)\b[a-z]{3,}[-_]\d{2,}\b")
CONFIDENTIAL=re.compile(r"(?i)\b(secret|private|confidential|between us|don.t tell|do not tell|only you|whisper)\b")


def _marker_key(value):return re.sub(r"[^a-z0-9]","",value.casefold())


def scoped_sources(session,actor,ids):
    owner=session._owner(actor);sources=[];seen=set()
    for memory_id in ids:
        memory=owner.get_memory(memory_id)
        if not memory:continue
        for event_id in memory.event_ids:
            event=owner.event(event_id)
            if not event or not event["event_key"].startswith("world:"):continue
            key=event["event_key"].removeprefix("world:")
            row=session.db.execute("SELECT seq,stamp,event_key,kind,actor,audience,room,text FROM events WHERE event_key=? AND routed=1",(key,)).fetchone()
            if not row or key in seen:continue
            recipients=json.loads(row["audience"])
            if actor not in recipients:continue
            seen.add(key)
            sources.append({"source_id":memory_id,"event_key":key,"journal_seq":row["seq"],"timestamp":row["stamp"],"sender":row["actor"],"kind":row["kind"],"channel":row["room"],
                            "audience":recipients,"text":row["text"]})
    return sorted(sources,key=lambda source:source["journal_seq"])


def provenance(session,actor,ids):
    lines=[]
    for source in scoped_sources(session,actor,ids):
        lines.append(f"Memory {source['source_id']}: {source['kind']} in {source['channel']}; from {source['sender']}; actual recipients {', '.join(source['audience'])}.")
    return "\n".join(lines)


def _json_object(text):
    decoder=json.JSONDecoder()
    for position,char in enumerate(text):
        if char!="{":continue
        try:
            result,_=decoder.raw_decode(text[position:])
            if isinstance(result,dict):return result
        except ValueError:pass
    raise ProviderError("Privacy review did not return a structured decision")


def _private(source):
    return source["kind"] in {"message","phone_system"} or (source["kind"] in {"dialogue","action"} and (len(source["audience"])<=2 or CONFIDENTIAL.search(source["text"])))


def _bare_gesture(payload):
    """A simple ordinary gesture without spoken content carries no private fact."""
    if payload.get("dialogue","").strip():return False
    return bool(re.fullmatch(r"(?i)(?:I\s+)?(?:(?:gives?|offers?)\s+(?:a\s+)?(?:(?:small|brief|subtle|slight|quiet|gentle|discreet|single)\s+){0,3}(?:nod|smile|wink)|(?:nods?|smiles?|winks?)(?:\s+(?:slightly|briefly|quietly|gently|discreetly|once|twice)){0,2})[.!]?",payload.get("action","").strip()))


def guard_payload(session,actor,payload,audience,turn,model):
    """Approve declared transfers and withhold accidental private disclosure.

    Exact canary IDs have a deterministic check. A second scoped model review
    checks natural-language disclosures. It never sees another owner's store.
    """
    candidate="\n".join(filter(None,[payload.get("dialogue"),payload.get("action")]))
    if not candidate or len(audience)<=1:return payload
    if _bare_gesture(payload):return payload
    with session.lock:
        sources=scoped_sources(session,actor,payload.get("context_ids",[]))
    destination=set(audience)
    private=[s for s in sources if _private(s) and not destination<=set(s["audience"])]
    if not private:return payload
    shared=[s for s in sources if destination<=set(s["audience"])]
    shared_markers={_marker_key(marker) for s in shared for marker in MARKER.findall(s["text"])}
    declarations={item["source_id"]:item["reason"] for item in payload.get("disclosures",[]) if item["reason"]}
    own_location=own_location_disclosed(payload.get("dialogue",""),session.npc_location(actor))
    if own_location:
        for source in private:
            if (source["sender"]==actor and source["event_key"].endswith(":travel:location")
                    and source["channel"]==own_location and source["text"]==f"Travels to {own_location}."):
                declarations[source["source_id"]]="Voluntary sharing of my own verified current location."
    allowed={s["source_id"] for s in private if s["source_id"] in declarations}
    allowed_markers={_marker_key(marker) for s in private if s["source_id"] in allowed for marker in MARKER.findall(s["text"])}
    normalized_candidate=_marker_key(candidate)
    released=set();blocked=set()
    for source in private:
        hits={_marker_key(marker) for marker in MARKER.findall(source["text"])}-shared_markers
        disclosed={marker for marker in hits if marker in normalized_candidate}
        if disclosed-allowed_markers:blocked.add(source["source_id"])
        if disclosed and source["source_id"] in allowed:released.add(source["source_id"])
    if not blocked:
        prompt={"actor":actor,"new_actual_audience":list(audience),"candidate_visible_text":candidate,
                "private_receipts":private,"already_shared_sources":shared,
                "declared_disclosures":[{"source_id":i,"reason":declarations[i]} for i in allowed]}
        messages=[{"role":"system","content":"You are a host-only privacy reviewer, not a roleplay character. Review the candidate visible reply for whether it actually communicates particular details from private receipts to any new recipient. A subtle nod, wink, glance, generic acknowledgment that one remembers, generic emotion, question, ordinary opinion or unrelated topic is fine. These do not expose the contents of the private source merely because the source explains the behavior. Block only concrete private information actually stated or unambiguously conveyed in the visible candidate. A private fact already present in already_shared_sources is not a new disclosure. A source can be deliberately disclosed only if its source_id is listed in declared_disclosures; a verified voluntary current-location self-disclosure may be declared by the host. If several receipts repeat exactly the same fact, one declaration suffices for that fact. Identify actual new disclosures, including paraphrases. Return JSON only: {\"revealed_source_ids\":[ids from private_receipts],\"blocked_source_ids\":[ids newly revealed without declaration]}. Never reproduce private text in your answer. Do not flag a detail merely because the same general subject is mentioned."},
                  {"role":"user","content":json.dumps(prompt,ensure_ascii=False,separators=(",",":"))}]
        for attempt in range(2):
            started=time.monotonic();reply=None
            try:
                request=messages if attempt==0 else [messages[0],messages[1],{"role":"user","content":"Return exactly one JSON object with both required array keys revealed_source_ids and blocked_source_ids. Use empty arrays when no private detail is revealed. No prose or alternative fields."}]
                reply=session.provider.chat(request,model=model,max_tokens=260,temperature=.0)
                review=_json_object(reply.content)
                if not isinstance(review.get("revealed_source_ids"),list) or not isinstance(review.get("blocked_source_ids"),list):
                    raise ProviderError("Malformed privacy review")
                legal={s["source_id"] for s in private}
                revealed={i for i in review["revealed_source_ids"] if type(i) is int and i in legal}
                blocked.update(i for i in review["blocked_source_ids"] if type(i) is int and i in legal and i not in allowed)
                released.update(revealed&allowed)
                with session.lock:session._log_call("chat",actor,model,turn,{"phase":"privacy_review","seconds":reply.seconds,"attempts":reply.attempts,"usage":reply.usage})
                break
            except ProviderError as exc:
                with session.lock:session._log_call("chat",actor,model,turn,{"phase":"privacy_review","seconds":time.monotonic()-started,"attempts":reply.attempts if reply else exc.attempts,"usage":reply.usage if reply else exc.usage,"error":str(exc)})
                malformed=reply is not None or "no visible reply" in str(exc)
                if attempt==0 and malformed:continue
                # The host cannot confidently publish a potentially sensitive reply.
                blocked.update(s["source_id"] for s in private if s["source_id"] not in allowed)
                break
    if blocked:
        return {**payload,"dialogue":"","action":"","silent":True,"privacy_withheld":True,"privacy_blocked_ids":sorted(blocked),"released_disclosures":[]}
    records=[{"source_id":s["source_id"],"source_event_key":s["event_key"],"reason":declarations[s["source_id"]]} for s in private if s["source_id"] in released]
    return {**payload,"released_disclosures":records}


def record_disclosures(session,actor,event_key,payload):
    for item in payload.get("released_disclosures",[]):
        session.db.execute("INSERT OR IGNORE INTO disclosure_events VALUES(?,?,?,?,?)",(event_key,actor,item["source_id"],item["source_event_key"],item["reason"]))
