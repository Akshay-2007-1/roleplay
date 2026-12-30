"""A bounded second look at explicit historical claims, using one owner's evidence."""
import json
import re
import time

from .privacy import _json_object,scoped_sources
from .provider import ProviderError


QUESTION=re.compile(r"(?i)\b(remember|recall|remind|earlier|previous|original|at the start|first meeting|did (?:i|you|anyone|someone) (?:hear|tell|give|say)|were you told|have you (?:heard|received)|do you know the exact)\b")
CLAIM=re.compile(r"(?i)\b(remember|recall|we (?:talked|discussed|agreed|met)|you (?:told|mentioned|said|asked)|I (?:don.t know|didn.t hear|wasn.t (?:there|told)|can.t remember|have no (?:record|memory|knowledge)))\b")


def review_recall(session,actor,query,turn,prepared,payload,metrics):
    visible=" ".join(filter(None,[payload.get("dialogue"),payload.get("action")]))
    if not visible or not QUESTION.search(query) or not CLAIM.search(visible) or payload.get("deception"):
        return payload,metrics
    with session.lock:
        evidence=scoped_sources(session,actor,payload.get("context_ids",[]))
    messages=[{"role":"system","content":"You are a host-only recall reviewer. Check the draft character response against the actual received evidence supplied for this one character. Flag a prior meeting, conversation, statement, or detail claimed as remembered when the evidence does not support it. Also flag denying receipt or knowledge when an exact answer is clearly supplied. A deliberate refusal to disclose a remembered secret is allowed, and ordinary opinion, body language or uncertain statements need no revision. Do not expose new facts to the character beyond their supplied evidence. Return JSON exactly: {\"needs_revision\":false,\"reason\":\"\"} or {\"needs_revision\":true,\"reason\":\"a brief grounding correction using only the offered evidence\"}."},
              {"role":"user","content":json.dumps({"actor":actor,"question":query,"candidate":visible,"owner_sources":evidence},ensure_ascii=False,separators=(",",":"))}]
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
    correction={"role":"user","content":"Before committing your reply, re-check the personally delivered historical evidence. If the evidence contains the answer, use it accurately unless you deliberately choose to keep it private; say you know but decline in that case. If you did not receive the information, don't imply you were present or discussed it. Use the same character voice and return the same structured JSON response."}
    try:
        revised,new_metrics=session._complete(actor,turn,([*messages,correction],ids,affect),model,max_tokens=750,phase="recall_revision")
        revised["recall_revision"]=True
        return revised,new_metrics
    except ProviderError:
        return payload,metrics
