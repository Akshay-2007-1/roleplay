"""A bounded second look at explicit historical claims, using one owner's evidence."""
import json
import re
import time
from difflib import SequenceMatcher

from .privacy import _json_object,scoped_sources
from .provider import ProviderError
from .roster import get_character


QUESTION=re.compile(r"(?i)\b(remember|recall|remind|earlier|previous|original|at the start|first meeting|did (?:i|you|anyone|someone) (?:hear|tell|give|say)|were you told|have you (?:heard|received)|do you know the exact|I (?:already|just) (?:said|told|gave)|I said already|didn.t I (?:say|tell)|as I said|what (?:reason|explanation)\s+(?:did|I|you)|why did I|what I (?:actually )?(?:said|told|gave|explained))\b")
CLAIM=re.compile(r"(?i)\b(remember|recall|we (?:talked|discussed|agreed|met)|you (?:told|mentioned|said|asked)|you (?:have not|haven.t|never|did not|didn.t)\s+(?:(?:really|actually|specifically|ever)\s+)?(?:provided|provide|told|tell|said|say|given|give|explained|explain|mentioned|mention)|I (?:don.t know|didn.t hear|wasn.t (?:there|told)|can.t remember|have no (?:record|memory|knowledge)))\b")
NEW_DETAIL=re.compile(r"(?i)\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|monday|tuesday|wednesday|thursday|friday|saturday|sunday|times a week|homework|schedule|available|instead|actually|changed|correction)\b")
APOLOGY=re.compile(r"(?i)\b(?:sorry|apolog(?:y|ies|ize|ise)|forgive)\b")


def review_recall(session,actor,query,turn,prepared,payload,metrics):
    visible=" ".join(filter(None,[payload.get("dialogue"),payload.get("action")]))
    if not visible or not QUESTION.search(query) or not CLAIM.search(visible) or payload.get("deception"):
        return payload,metrics
    with session.lock:
        evidence=scoped_sources(session,actor,payload.get("context_ids",[]))
    people={actor,*[person for source in evidence for person in source["audience"]]}
    identities={person:list(dict.fromkeys([get_character(person).name,*get_character(person).name.split(),*get_character(person).aliases])) for person in people}
    messages=[{"role":"system","content":"You are a host-only recall reviewer. Check the draft character response against the actual received evidence supplied for this one character. Flag a prior meeting, conversation, statement, or detail claimed as remembered when the evidence does not support it. Also flag denying receipt or knowledge when an exact answer is clearly supplied. When asked what reason or explanation someone gave, distinguish what was said at the original event from explanations given later. A draft that only denies an explanation at the original moment should still identify the later explanation if the question asks for the remembered reason and evidence supplies it. A deliberate refusal to disclose a remembered secret is allowed, and ordinary opinion, simple recall acknowledgment, body language or uncertain statements need no revision. Treat names, surnames, given names and aliases listed in the identity map for the same person as equivalent. The journal_seq field is chronological; a larger value occurred later. Memory/source IDs are identifiers, not chronological order. The question is the newest trigger. Do not expose new facts to the character beyond their supplied evidence. Return JSON exactly: {\"needs_revision\":false,\"reason\":\"\"} or {\"needs_revision\":true,\"reason\":\"a brief grounding correction using only the offered evidence\"}."},
              {"role":"user","content":json.dumps({"actor":actor,"question":query,"candidate":visible,"identity_names":identities,"owner_sources":evidence},ensure_ascii=False,separators=(",",":"))}]
    model=metrics["model"];started=time.monotonic();reply=None
    try:
        reply=session.provider.chat(messages,model=model,max_tokens=240,temperature=0.)
        decision=_json_object(reply.content)
        if type(decision.get("needs_revision")) is not bool:raise ProviderError("Malformed recall review")
        with session.lock:session._log_call("chat",actor,model,turn,{"phase":"recall_review","seconds":reply.seconds,"attempts":reply.attempts,"usage":reply.usage})
    except ProviderError as exc:
        with session.lock:session._log_call("chat",actor,model,turn,{"phase":"recall_review","seconds":time.monotonic()-started,"attempts":reply.attempts if reply else exc.attempts,"usage":reply.usage if reply else exc.usage,"error":str(exc)})
        return payload,metrics
    if not decision["needs_revision"]:
        return payload,metrics
    messages,ids,affect=prepared
    # The revision uses the original owner evidence, not a fabricated recap or
    # new state. Keep the host review's instruction generic to avoid echoing an
    # unverified reviewer explanation as a fact.
    correction={"role":"user","content":"Before committing your reply, re-check the personally delivered historical evidence. If the evidence contains the answer, use it accurately unless you deliberately choose to keep it private; say you know but decline in that case. Distinguish what happened originally from explanations or corrections received later and answer the actual latest question. If you did not receive the information, don't imply you were present or discussed it. Use the same character voice and return the same structured JSON response."}
    try:
        revised,new_metrics=session._complete(actor,turn,([*messages,correction],ids,affect),model,max_tokens=750,phase="recall_revision")
        revised["recall_revision"]=True
        return revised,new_metrics
    except ProviderError:
        return payload,metrics


def review_current_update(session,actor,query,turn,prepared,payload,metrics):
    """Give a stale draft one bounded revision when a concrete update arrives."""
    dialogue=payload.get("dialogue","")
    if not dialogue or not NEW_DETAIL.search(query) or payload.get("deception"):
        return payload,metrics
    with session.lock:
        last=session.db.execute("SELECT text FROM events WHERE actor=? AND kind IN ('dialogue','message') AND routed=1 ORDER BY seq DESC LIMIT 1",(actor,)).fetchone()
    repeated=bool(last and SequenceMatcher(None,last["text"].casefold(),dialogue.casefold()).ratio()>=.70)
    stale_apology=bool(APOLOGY.search(dialogue) and not APOLOGY.search(query) and last and APOLOGY.search(last["text"]))
    if not (repeated or stale_apology):
        return payload,metrics
    messages,ids,affect=prepared
    correction={"role":"user","content":"Your draft may be answering an older message. The latest delivered message contains a new concrete detail. Re-read that exact trigger, explicitly acknowledge the new information, and respond to it naturally in your own voice. You may reject an incomplete or unacceptable offer, but state what was supplied and ask only for what is missing. Do not repeat a response to an earlier apology or imply the newly supplied information was absent. Return the same structured JSON, including your own movement decision if relevant."}
    try:
        revised,new_metrics=session._complete(actor,turn,([*messages,correction],ids,affect),metrics["model"],max_tokens=750,phase="current_update_revision")
        revised["current_update_revision"]=True
        return revised,new_metrics
    except ProviderError:
        return payload,metrics
