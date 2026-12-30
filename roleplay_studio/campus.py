"""Campus locations and explicit natural-language travel actions."""
import re

from .roster import ROSTER


VENUES={
    "Classroom 1-A":"Class A's classroom; desks and a shared noticeboard.",
    "Classroom 1-B":"Class B's classroom; classmates may be organizing their schoolwork.",
    "Classroom 1-C":"Class C's classroom; a few desks are arranged for group discussion.",
    "Classroom 1-D":"Class D's classroom; rows of desks and a shared noticeboard.",
    "Library":"Quiet bookshelves, study tables and reading areas.",
    "School rooftop":"An open rooftop with a view of the campus.",
    "Cafeteria":"The school cafeteria, with tables and a food counter.",
    "Keyaki Mall":"Shops, cafés and student meeting places at Keyaki Mall.",
    "Campus courtyard":"An outdoor campus courtyard with paths and benches.",
    "Gymnasium":"The school's indoor sports facility.",
    "Dormitory lobby":"The shared entrance and lounge of the student dormitories.",
    "West study lounge":"A common study room with tables for small groups.",
    "East corridor":"A quiet hallway connecting the school buildings.",
    "Incoming Classroom A":"A classroom reserved for the incoming Class A cohort.",
    "Incoming Classroom B":"A classroom reserved for the incoming Class B cohort.",
    "Incoming Classroom C":"A classroom reserved for the incoming Class C cohort.",
    "Incoming Classroom D":"A classroom reserved for the incoming Class D cohort.",
    "Faculty office":"A public-facing faculty work area and reception desk.",
    "Student council room":"A meeting space used by council members and senior students.",
}

ALIASES={
    "Classroom 1-A":("classroom 1-a","class 1a","class a classroom","class 1-a classroom","class a"),
    "Classroom 1-B":("classroom 1-b","class 1b","class b classroom","class 1-b classroom","class b"),
    "Classroom 1-C":("classroom 1-c","class 1c","class c classroom","class 1-c classroom","class c"),
    "Classroom 1-D":("classroom 1-d","class 1d","class d classroom","class 1-d classroom","class d"),
    "Library":("library study corner","library","reading room"),
    "School rooftop":("school rooftop","rooftop","roof"),
    "Cafeteria":("school cafeteria","cafeteria","canteen","mess hall","dining hall","mess"),
    "Keyaki Mall":("keyaki mall café","keyaki mall cafe","keyaki mall","mall","cafe","café"),
    "Campus courtyard":("campus courtyard","courtyard"),
    "Gymnasium":("gymnasium","gym"),
    "Dormitory lobby":("dormitory lobby","dormitories","dormitory","dorms","dorm"),
    "West study lounge":("west study lounge","study lounge"),
    "East corridor":("east corridor","hallway","corridor"),
    "Incoming Classroom A":("incoming classroom a","incoming class a room"),
    "Incoming Classroom B":("incoming classroom b","incoming class b room"),
    "Incoming Classroom C":("incoming classroom c","incoming class c room"),
    "Incoming Classroom D":("incoming classroom d","incoming class d room"),
    "Faculty office":("faculty office","staff room","teachers' office"),
    "Student council room":("student council room","council office"),
}


def match_venue(text):
    normalized=text.casefold()
    candidates=[]
    for venue,aliases in ALIASES.items():
        for alias in aliases:
            match=re.search(r"(?<!\w)"+re.escape(alias)+r"(?!\w)",normalized)
            if match:
                candidates.append((match.start(),-len(alias),venue))
    return min(candidates)[2] if candidates else None


def location_key(text):
    return match_venue(text) or text.strip()


def travel_destination(text):
    intent=travel_intent(text)
    return intent["destination"] if intent else None


def travel_intent(text):
    """Recognize definite travel and present-tense proposals in ordinary chat."""
    normalized=text.strip().strip("*").strip()
    if normalized.casefold().startswith("/go "):
        tail=normalized[4:].split(" with ",1)[0].strip()
        return {"destination":match_venue(tail) or tail,"intent":"override"} if 1<=len(tail)<=120 else None
    prefix=re.match(r"(?i)^(?:(?:i\s+(?:want|intend|plan|would like|need)\s+to|i think i(?:'ll| will)|let's|shall we)\s+|(?:i(?:'m| am)\s+)|(?:i\s+)?)",normalized)
    tail=normalized[prefix.end():]
    movement=re.match(r"(?i)^(?:go(?:ing)?|head(?:ing)?|walk(?:ing)?|leave|leaving|return(?:ing)?|move|moving|step(?:ping)?|enter(?:ing)?|make my way)\b(?:\s+(?:out|back|over|down|up|toward|to|into|for|towards))*\s+",tail)
    if not movement:return None
    tail=re.sub(r"(?i)^\s*(?:the|our|my)\s+","",tail[movement.end():])
    # Destination must be the object of the movement, not a later discussion.
    for venue,aliases in ALIASES.items():
        for alias in sorted(aliases,key=len,reverse=True):
            if re.match(re.escape(alias)+r"(?:\b|$)",tail,re.I):
                proposed=bool(re.search(r"(?i)want|intend|plan|would like|need|think|let's|shall",prefix.group(0)))
                return {"destination":venue,"intent":"proposal" if proposed else "attempt"}
    return None


def possible_travel(text):
    return bool(match_venue(text) and re.search(r"(?i)\b(?:go|going|head|heading|walk|walked|move|moving|leave|left|return|enter|step|arrive|travel|meet)\b",text))


def room_departure(payload, origin, query=""):
    """Resolve only this NPC's committed departure, never another person's.

    A stated future intention or gesture toward a door is not travel. Legacy
    replies that explicitly describe walking out can still leave the room even
    when the structured field is omitted; an unstated destination stays unknown.
    """
    action=payload.get("action","")
    completed=re.search(r"(?i)\b(?:walks? out of|steps? out of|exits?|leaves?)\s+(?:the\s+)?(?:classroom|room|library|cafeteria|lounge|office|gymnasium|hall|building)\b",action)
    if payload.get("room_move") == "stay" and not completed:
        return None
    dialogue=payload.get("dialogue","")
    immediate=re.search(r"(?i)\bI(?:['’]ll| will)\s+(?:go ahead|head (?:out|over|to)|leave)\b",dialogue)
    ready=re.search(r"(?i)\b(?:shoulders? (?:\w+ )?bag|turns? toward (?:the )?door|gestures? (?:toward|to) (?:the )?door)\b",action)
    offered=match_venue(query) if immediate and ready else None
    if payload.get("room_move") != "depart" and not completed and not offered:
        return None
    destination=payload.get("destination")
    if destination not in VENUES and destination!="?":
        destination=match_venue(destination or "") or match_venue(dialogue) or offered or "?"
    if destination==location_key(origin):
        return "?" if completed else None
    return destination


def own_location_disclosed(text, current):
    """Recognize a voluntary, verified first-person current-location statement."""
    if current not in VENUES:
        return None
    for match in re.finditer(r"(?i)\b(?:I(?:['’]m| am)(?:\s+currently)?\s+(?:in|at|inside|by)|I(?:['’]ve| have)\s+(?:just\s+)?(?:arrived|reached)\s+(?:at\s+)?|my (?:current )?location is)\s+([^.!?\n]{1,100})",text):
        if match_venue(match.group(1))==current:
            return current
    return None


def default_location(actor):
    if actor=="shiina":return "Library"
    if actor=="kamuro":return "Keyaki Mall"
    group=ROSTER[actor].group
    for letter in "ABCD":
        if group.startswith(f"Class {letter} "):
            return f"Classroom 1-{letter}"
        if group.startswith(f"Incoming Class {letter} "):
            return f"Incoming Classroom {letter}"
    if group=="Faculty & administration":return "Faculty office"
    if group=="Senior students & alumni":return "Student council room"
    if group=="Outside school & White Room":return None
    return "Campus courtyard"


def scheduled_obligation(actor, clock):
    """Ordinary school-day commitments; scene continuity can override attendance."""
    minute=int(clock)%1440
    group=ROSTER[actor].group
    campus=default_location(actor)
    classroom=campus if campus and (campus.startswith("Classroom") or campus.startswith("Incoming Classroom")) else None
    if group=="Faculty & administration" and 480<=minute<915:
        return "Faculty office","Faculty office hours"
    if group=="Senior students & alumni" and 930<=minute<1020:
        return "Student council room","Senior coordination and council work"
    if not classroom:
        return None
    if 500<=minute<720 or 780<=minute<915:
        return classroom,"Scheduled class session"
    if 720<=minute<780:
        return "Cafeteria","Lunch break"
    if minute>=1260 or minute<420:
        return "Dormitory lobby","Evening dormitory routine"
    return None


def named_companions(text, present):
    """An explicit 'with NAME' is an invitation, never compulsory attendance."""
    match=re.search(r"(?i)\bwith\s+(.+)",text)
    if not match:
        return []
    fragment=match.group(1).casefold()
    result=[]
    for actor in present:
        profile=ROSTER[actor]
        names=(profile.name,actor,*profile.aliases)
        if any(re.search(r"(?<!\w)"+re.escape(name.casefold())+r"(?!\w)",fragment) for name in names):
            result.append(actor)
    return result
