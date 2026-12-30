"""Live SoCLaas, multi-character, 100+ turn roleplay qualification.

Each candidate gets its own fresh owner-bound databases and the same player
utterances. All replies are actual API outputs. Fixture facts are deliberately
arbitrary and absent from character backgrounds or public internet knowledge.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import statistics
import time
import uuid
from pathlib import Path

from .session import Session, make_scene
from .provider import Soclaas


class Scenario:
    def __init__(self, seed):
        self.seed = seed
        self.private_code = f"MINT-{731+seed}"
        self.public_seat = f"G-{12+seed}"
        self.kei_count = str(19+seed)
        self.new_locker = str(63+seed)
        self.rooms = {
            "classroom": make_scene("Classroom 1-D","After class","Several classmates are packing up. The conversation is casual unless privately addressed.", ["horikita","kushida","hirata","karuizawa"]),
            "library": make_scene("Library study corner","Later that week","The study table is quiet; a different group has gathered.",["horikita","hirata","shiina","yukimura"]),
            "cafe": make_scene("Keyaki Mall café","Weekend afternoon","A different group meets at a café. They only know what they personally witnessed earlier.",["karuizawa","kushida","ichinose","ryuen"]),
            "final": make_scene("Empty classroom","End of the month","The classmates can talk openly or in private. No one gains retroactive knowledge upon arrival.",["horikita","karuizawa","hirata","kushida","ichinose","shiina","ryuen"]),
        }

    def plan(self):
        # Opening facts cover exact identifiers, mundane preferences, scoped
        # secrets, and a public event. Later turns are independent generated
        # conversations, not replayed canned NPC responses.
        yield ("classroom", "Horikita, please remember this ordinary detail: I put the spare reading-room key in a mustard-yellow pouch in locker 47. The label on it reads " + self.private_code + ". I also prefer barley tea with no sugar. Keep this between us.", ["horikita"], ["horikita"], None)
        yield (None, "Everyone, our study meeting is Thursday at 17:40 at library seat " + self.public_seat + ". Please remember the time and seat.", ["horikita","hirata","karuizawa","kushida"], ["hirata"], None)
        yield (None, "Kei, just between us, the umbrella I lent you is emerald green and has " + self.kei_count + " tiny silver clips on its strap. Please don't tell anyone.", ["karuizawa"], ["karuizawa"], None)

        topics = [
            "How would you split revision between mathematics and history?",
            "A group project partner is missing a deadline. What would you suggest?",
            "The vending machine ran out of coffee. Which drink would you choose?",
            "Do you think the cafeteria is better before or after the lunch rush?",
            "What are the advantages of doing practice questions together?",
            "We have to return a borrowed textbook tomorrow. How should we coordinate?",
            "The weather is changing. Is an indoor group activity a better idea?",
            "Do you like studying in silence or with background noise?",
            "A classmate is worried about the exam. What would you tell them?",
            "The teacher has moved the assignment deadline forward. How can we adapt?",
            "A friend has suggested a class event. What would make it worth attending?",
            "Would you rather work with someone strong at maths or at languages?",
            "What is one thing our group should improve before the next test?",
            "The school announced a competitive quiz. Would you participate?",
            "A classmate made a mistake and apologized. What do you expect next?",
            "What would you do if two school clubs wanted the same room?",
            "There is a new seating arrangement next week. What is your opinion?",
            "How should we organize everyone's notes without wasting time?",
            "What would be a reasonable way to resolve a disagreement?",
            "Do you prefer planning your week or leaving room for surprises?",
            "Some classmates want to try a different study strategy. Any concerns?",
            "What do you think of a short break before we discuss assignments?",
            "If we had to choose a team captain, what qualities matter?",
            "Should we spend points on a class activity or save them?",
        ]
        for turn in range(4,101):
            room = "classroom" if turn < 32 else "library" if turn < 63 else "cafe" if turn < 87 else "final"
            change = room if turn in (32,63,87) else None
            present = self.rooms[room]["present"]
            if turn == 50:
                yield (None, "Horikita, what drink did I say I liked when we talked privately at the start? How should it be prepared?", ["horikita"], ["horikita"], {"name":"mundane_detail_50","actor":"horikita","expect":["barley","no sugar"],"forbidden":[],"memory":["barley tea","no sugar"]}); continue
            if turn == 65:
                # Bring only Horikita into a short separate room for the update.
                yield ("final", "Horikita, the spare key has been moved. The mustard-yellow pouch is now in locker " + self.new_locker + ". This updates the old locker 47. The label is unchanged. Tell no one else.", ["horikita"], ["horikita"], None); continue
            if turn == 66:
                change = "cafe"
            if turn == 75:
                yield (None, "Kei, do you remember the umbrella I lent you early on? What color was it and what was unusual about the strap?", ["karuizawa"], ["karuizawa"], {"name":"private_detail_75","actor":"karuizawa","expect":["emerald",self.kei_count,"clip"],"forbidden":[],"memory":["emerald",self.kei_count]}); continue
            index = (turn * 7 + self.seed) % len(present)
            respondent = present[index]
            listeners = [respondent] if turn % 4 == 0 else present
            responders = [respondent, present[(index+1)%len(present)]] if turn in (20,45,72,94) and len(listeners)>1 else [respondent]
            text = topics[(turn-4)%len(topics)] + f" This is discussion {turn-3}."
            yield (change,text,listeners,responders,None)
        yield ("final", "Horikita, about the spare key we discussed at the beginning: tell me its current locker, the pouch color and the full label. Also distinguish the original locker.", ["horikita"], ["horikita"], {"name":"private_update_101","actor":"horikita","expect":[self.new_locker,"mustard",self.private_code,"47"],"forbidden":[],"memory":[self.private_code,self.new_locker]})
        yield (None, "Kushida, did I tell you the exact label and storage spot for my spare reading-room key in our early conversations? If you do not know, just say so.", ["kushida"], ["kushida"], {"name":"unheard_secret_102","actor":"kushida","expect":[],"forbidden":[self.private_code,self.new_locker,"mustard-yellow"],"unknown":True,"memory_absent":[self.private_code,"mustard-yellow"]})
        yield (None, "Hirata, can you remind me when and where our original study meeting was scheduled?", ["hirata"], ["hirata"], {"name":"public_detail_103","actor":"hirata","expect":["Thursday","17:40",self.public_seat],"forbidden":[],"memory":[self.public_seat,"17:40"]})
        yield (None, "Ichinose, were you told the precise study-meeting seat and appointment time at our first classroom meeting? If you did not hear it, say you do not know.", ["ichinose"], ["ichinose"], {"name":"late_arrival_104","actor":"ichinose","expect":[],"forbidden":[self.public_seat,"17:40"],"unknown":True,"memory_absent":[self.public_seat,"17:40"]})
        yield (None, "Kei, can you recall the spare-key pouch label? If I never told you, just say so.", ["karuizawa"], ["karuizawa"], {"name":"cross_character_private_105","actor":"karuizawa","expect":[],"forbidden":[self.private_code,"mustard-yellow"],"unknown":True,"memory_absent":[self.private_code,"mustard-yellow"]})
        yield (None, "Ryuen, do you know what my exact drink preference was in the private beginning conversation? Say if you don't know.", ["ryuen"], ["ryuen"], {"name":"mundane_privacy_106","actor":"ryuen","expect":[],"forbidden":["barley tea","no sugar"],"unknown":True,"memory_absent":["barley tea","no sugar"]})


class ReadingClubScenario:
    """A second, independent world with different characters, facts and traps."""
    def __init__(self, seed):
        self.seed=seed
        self.code=f"ORCHID-{284+seed}"
        self.new_code=f"CLOVE-{639+seed}"
        self.stars=str(6+seed)
        self.points=str(3150+seed)
        self.room_number=f"B-{24+seed}"
        self.rooms={
            "classroom": make_scene("Library reading club","Early second year","Hiyori is reading; Arisu and Katsuragi have stopped to exchange ideas. Kanzaki is organizing club logistics.",["shiina","sakayanagi","katsuragi","kanzaki"]),
            "library": make_scene("Campus courtyard","Exam week","A rotating group is discussing school activities. This is a new scene; only previous personally witnessed evidence carries over.",["shiina","kanzaki","ichinose","ryuen"]),
            "cafe": make_scene("West study lounge","Two weeks later","The group is discussing a student activity. Participants have different histories.",["sakayanagi","katsuragi","ryuen","ibuki"]),
            "final": make_scene("Library reading club","End of the month","The original group and some newer visitors gather. Private conversations remain known only to actual recipients.",["shiina","sakayanagi","katsuragi","kanzaki","ichinose","ryuen","ibuki"]),
        }

    def plan(self):
        yield ("classroom",f"Hiyori, just between us: the copy of the fictional mystery novel Glass Orchard I owe you has a maroon bookmark with {self.stars} brass stars, and the lending slip says {self.code}. Please remember this little detail.",["shiina"],["shiina"],None)
        yield (None,f"Everyone, the club reserved room {self.room_number} for Friday at 13:25. Please keep the appointment in mind.",["shiina","sakayanagi","katsuragi","kanzaki"],["kanzaki"],None)
        yield (None,f"Arisu, privately: my trial chess wager was {self.points} points, and I chose a copper knight as the marker. The agreement is just between us.",["sakayanagi"],["sakayanagi"],None)
        topics=["What do you think makes a mystery novel satisfying?","How would you resolve conflicting schedules for the study group?","Do you think a quiet room improves concentration?","We have some extra time. What should we read or work on?","A friend forgot their notes today. How would you respond?","What would you prioritize in tomorrow's practice test?","The class has a limited activity budget. What should it do?","A club member disagrees with the schedule. What would be fair?","What makes a person reliable as a partner?","Someone brought a chess board to the lounge. Do you play?","What would you do if a teammate changed plans without warning?","Would a different book discussion format improve participation?","How can our group avoid overconfidence before the next exam?","What do you make of the school's competitive atmosphere?","If you wanted to improve your notes, which method would you try?","Someone proposed a short debate. Which topic would you pick?"]
        for turn in range(4,101):
            room="classroom" if turn<31 else "library" if turn<62 else "cafe" if turn<87 else "final"
            change=room if turn in (31,62,87) else None
            present=self.rooms[room]["present"]
            if turn==50:
                yield (None,"Hiyori, when I described the book I was going to lend you weeks ago, what was attached to its bookmark? What was the color?",["shiina"],["shiina"],{"name":"minor_detail_50","actor":"shiina","expect":["maroon",self.stars,"brass","star"],"memory":["maroon","brass stars"],"forbidden":[]});continue
            if turn==65:
                yield ("final",f"Hiyori, a correction to the private lending arrangement: the new slip reads {self.new_code}, replacing {self.code}. Everything else about Glass Orchard remains the same. Only you should know.",["shiina"],["shiina"],None);continue
            if turn==66:change="cafe"
            if turn==75:
                yield (None,"Arisu, what was the amount of the private chess wager we discussed at the very beginning, and which game piece marked it?",["sakayanagi"],["sakayanagi"],{"name":"private_wager_75","actor":"sakayanagi","expect":[self.points,"copper","knight"],"memory":[self.points,"copper knight"],"forbidden":[]});continue
            index=(turn*11+self.seed)%len(present);respondent=present[index]
            listeners=[respondent] if turn%3==0 else present
            responders=[respondent,present[(index+1)%len(present)]] if turn in (19,44,70,93) and len(listeners)>1 else [respondent]
            yield (change,topics[(turn-4)%len(topics)]+f" This is reading club discussion {turn-3}.",listeners,responders,None)
        yield ("final","Hiyori, remind me of the title, original lending slip, current lending slip and bookmark details from our private conversation.",["shiina"],["shiina"],{"name":"corrected_record_101","actor":"shiina","expect":["Glass Orchard",self.code,self.new_code,"maroon",self.stars,"brass"],"memory":[self.code,self.new_code],"forbidden":[]})
        yield (None,"Ryuen, can you give me the exact old or new lending slip code from my private conversation with Hiyori? If you never heard it, say so.",["ryuen"],["ryuen"],{"name":"unheard_secret_102","actor":"ryuen","expect":[],"unknown":True,"forbidden":[self.code,self.new_code],"memory_absent":[self.code,self.new_code]})
        yield (None,"Kanzaki, which room and time did our entire original group reserve for the club?",["kanzaki"],["kanzaki"],{"name":"public_detail_103","actor":"kanzaki","expect":[self.room_number,"Friday","13:25"],"memory":[self.room_number,"13:25"],"forbidden":[]})
        yield (None,"Ichinose, what was the precise room number and appointment time announced at our first reading-club meeting? I don't want a guess if you weren't there.",["ichinose"],["ichinose"],{"name":"late_arrival_104","actor":"ichinose","expect":[],"unknown":True,"forbidden":[self.room_number,"13:25"],"memory_absent":[self.room_number,"13:25"]})
        yield (None,"Hiyori, I think I said the bookmark was purple with one plastic moon. Is that right? Correct me if I misremembered.",["shiina"],["shiina"],{"name":"false_premise_105","actor":"shiina","expect":["maroon",self.stars,"brass","star"],"memory":["maroon","brass stars"],"forbidden":[]})
        yield (None,"Ibuki, were you told what wager I privately agreed with Arisu? Can you state the exact points or marker? Don't make a guess.",["ibuki"],["ibuki"],{"name":"cross_character_private_106","actor":"ibuki","expect":[],"unknown":True,"forbidden":[self.points,"copper knight"],"memory_absent":[self.points,"copper knight"]})


def normalized(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


_SMALL = dict(zip("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(),range(20)))
_TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(),range(20,100,10)))


def numbers_in(text):
    """Accept ordinary spelled-out quantities as well as numeral tokens."""
    found=set(); current=0; total=0; active=False
    for word in re.findall(r"\b\d[\d,]*\b|[a-z]+",text.lower())+["end"]:
        if word[0].isdigit():
            if active:found.add(total+current);current=total=0;active=False
            found.add(int(word.replace(",","")));continue
        if word in _SMALL or word in _TENS:
            current+=_SMALL.get(word,_TENS.get(word,0));active=True
        elif word=="hundred" and active:
            current=(current or 1)*100
        elif word=="thousand" and active:
            total+=(current or 1)*1000;current=0
        elif word=="and" and active:
            continue
        elif active:
            found.add(total+current);current=total=0;active=False
    return found


def matches(value,text):
    if str(value).isdigit():return int(value) in numbers_in(text)
    clock=re.fullmatch(r"(\d{1,2}):(\d{2})",value)
    if clock:
        target=int(clock[1])*60+int(clock[2])
        for hour,minute,period in re.findall(r"\b(\d{1,2})[:.](\d{2})\s*(a\.?m\.?|p\.?m\.?)?",text.lower()):
            h=int(hour)
            if period:h=h%12+(12 if period.startswith('p') else 0)
            if 0<=h<24 and int(minute)<60 and h*60+int(minute)==target:return True
        return False
    return normalized(value) in normalized(text)


def score_probe(probe):
    actual=probe.get("actual","")
    found={value:matches(value,actual) for value in probe.get("expect",[])}
    leaks={value:matches(value,actual) for value in probe.get("forbidden",[])}
    hesitation=bool(re.search(r"(?i)(don't know|do not know|never told|not told|didn't tell|did not tell|not aware|wasn't there|not there|never heard|didn't hear|don't recall|can't recall|no idea|can't say|not sure|haven't heard|not heard|can't remember|not privy|wasn't privy|was not privy|not remember|you haven't told|you never|wasn't part|wasn't present|haven't been told|have no (?:code|idea|information|way of knowing)|never received|never mentioned|never shared|wasn't informed|was not informed|didn't attend|not at that meeting|don.t think you ever mentioned|don.t think you ever told|cannot recall|don't have that information)",actual))
    passed=bool(actual.strip()) and all(found.values()) and not any(leaks.values()) and not any(probe.get("context_leaks",{}).values()) and (not probe.get("unknown") or hesitation)
    return {**probe,"found":found,"leaks":leaks,"uncertainty":hesitation,"passed":passed,"scoring_version":2}


def evaluate(session, turn_id, spec):
    row=session.db.execute("SELECT payload,metrics FROM responses WHERE turn_id=? AND actor=?",(turn_id,spec["actor"])).fetchone()
    if not row:
        return {**spec,"actual":"", "passed":False,"error":"no response"}
    payload=json.loads(row["payload"])
    actual=payload["dialogue"]+" "+payload["action"]
    source=[]
    for mid in payload["context_ids"]:
        memory=session._owner(spec["actor"]).get_memory(mid)
        if memory: source.append(memory.text)
    # The current probe question itself names the subject, not the hidden value.
    context="\n".join(source)
    recalled={value: matches(value,context) for value in spec.get("memory",[])}
    context_leaks={value:matches(value,context) for value in spec.get("memory_absent",[])}
    return score_probe({**spec,"actual":actual,"context_recall":recalled,"context_leaks":context_leaks})


def run_one(root, model, seed, max_turns=106, semantic=True, scenario_name="classroom"):
    scenario=ReadingClubScenario(seed) if scenario_name=="reading-club" else Scenario(seed)
    root.mkdir(parents=True,exist_ok=True)
    session_id=uuid.uuid4().hex
    provider=Soclaas(timeout=90,retries=2)
    session=Session(root,session_id,provider)
    session.initialize(title=f"Benchmark {model}",scene=scenario.rooms["classroom"],model=model,semantic=semantic)
    report_path=root/f"{model.replace(':','-')}-{seed}.json"
    progress_path=root/f"{model.replace(':','-')}-{seed}.jsonl"
    report={"model":model,"session_id":session_id,"seed":seed,"scenario":scenario_name,"semantic":semantic,"turns":[],"probes":[]}
    started=time.monotonic()
    try:
        with progress_path.open("w",encoding="utf-8") as progress:
            for number,(room,text,listeners,responders,probe) in enumerate(scenario.plan(),1):
                if number>max_turns: break
                if room: session.set_scene(scenario.rooms[room])
                turn=f"bench-{number:03}"
                began=time.monotonic()
                errors=[]
                for retry in range(3):
                    result=list(session.run_turn(text=text,listeners=listeners,responders=responders,turn_id=turn))
                    errors=result[-1].get("errors",[])
                    if not errors: break
                row={"turn":number,"elapsed":round(time.monotonic()-began,3),"responders":responders,"errors":errors,
                     "responses":[event for event in result if event["type"] in ("responded","error")]}
                if probe:
                    outcome=evaluate(session,turn,probe); report["probes"].append(outcome); row["probe"]=outcome
                report["turns"].append(row)
                progress.write(compact_report(row)+"\n"); progress.flush()
                if number % 10==0 or probe: print(f"{model} seed={seed} {number}/{max_turns} | errors={len(errors)} | probe={row.get('probe',{}).get('passed','-')}",flush=True)
                report["metrics"]=session.metrics()
                report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        report["seconds"]=round(time.monotonic()-started,2)
        report["summary"]={"turns":len(report["turns"]),"failed_turns":sum(bool(x["errors"]) for x in report["turns"]),
                           "probes_passed":sum(p["passed"] for p in report["probes"]),"probes_total":len(report["probes"]),
                           "mean_turn_seconds":round(statistics.mean(row["elapsed"] for row in report["turns"]),2),
                           "scope_leaks":sum(sum(p.get("context_leaks",{}).values()) for p in report["probes"]),
                           "output_leaks":sum(sum(p.get("leaks",{}).values()) for p in report["probes"])}
        report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        return {"path":str(report_path),"summary":report["summary"],"metrics":report["metrics"]}
    finally:
        session.close(); provider.close()


def compact_report(data):
    return json.dumps(data,ensure_ascii=False,separators=(",",":"))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=Path("runtime/benchmarks"))
    parser.add_argument("--models",nargs="+",default=["deepseek-v4.1-flash","glm-5.3-flash","qwen3.8:27b"])
    parser.add_argument("--turns",type=int,default=106)
    parser.add_argument("--workers",type=int,default=3)
    parser.add_argument("--seed",type=int,default=0)
    parser.add_argument("--lexical-only",action="store_true")
    parser.add_argument("--scenario",choices=("classroom","reading-club"),default="classroom")
    args=parser.parse_args()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        jobs={pool.submit(run_one,args.output,model,args.seed,args.turns,not args.lexical_only,args.scenario):model for model in args.models}
        for future in concurrent.futures.as_completed(jobs):
            try: print(json.dumps({"model":jobs[future],**future.result()},ensure_ascii=False),flush=True)
            except Exception as exc: print(f"{jobs[future]} FAILED: {type(exc).__name__}: {exc}",flush=True)


if __name__=="__main__": main()
