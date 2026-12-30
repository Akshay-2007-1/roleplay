"""Live synthetic regression inspired by foreground roleplay feedback."""
import json
import uuid
from pathlib import Path

from .session import Session, make_scene
from .social_qualification import CapturingProvider, write_json


def main():
    output=Path("runtime/feedback-qualification")/uuid.uuid4().hex[:8]
    output.mkdir(parents=True)
    marker="CITRUS-7921"
    provider=CapturingProvider(output/"provider-calls.jsonl",[marker])
    session=Session(output/"worlds",uuid.uuid4().hex,provider)
    cast=["horikita","kushida","hirata"]
    session.initialize(title="Synthetic afternoon study plans",scene=make_scene("Classroom 1-D","After class","Students are packing their school bags.",cast),world_cast=cast,world_time="15:30")
    provider.bind(session)
    steps=[]

    def send(key,text,actor=None,kind="dialogue"):
        provider.step=key
        listeners=[actor] if actor else session.scene["present"]
        before=session.scene
        result=list(session.run_turn(text=text,listeners=listeners,responders=[],kind="message" if actor else kind,
                                     thread_id="dm:"+actor if actor else None,auto=True,turn_id=key))
        responses=[{"actor":row["actor"],**json.loads(row["payload"])} for row in session.db.execute("SELECT actor,payload FROM responses WHERE turn_id=?",(key,))]
        step={"key":key,"text":text,"before":before,"after":session.scene,"responses":responses,"errors":result[-1].get("errors",[])}
        steps.append(step)
        print(json.dumps({"key":key,"after":session.scene["present"],"replies":[{"actor":r["actor"],"dialogue":r["dialogue"],"action":r["action"],"room_move":r.get("room_move"),"destination":r.get("destination"),"revision":r.get("current_update_revision")} for r in responses],"errors":step["errors"]},ensure_ascii=False),flush=True)
        return step

    try:
        group=send("greeting","Hey everyone! What plans do you all have after class?")
        send("offer","I could help you with math practice.","horikita")
        send("apology","Sorry, I did not specify any times.","horikita")
        update=send("schedule","I can review algebra practice sets four times each week, Tuesday through Friday after four.","horikita")
        send("depart-invite","Kushida and Hirata, why don't you go on to the library and save us a table? I'll stay here to talk to Horikita and meet you later.")
        if any(actor in session.scene["present"] for actor in ("kushida","hirata")):
            send("wait","I wait for Hirata and Kushida to leave for the library before speaking privately.",kind="action")
        actual_departures={actor:session.npc_location(actor) for actor in ("kushida","hirata")}
        private_ok=None
        if session.scene["present"]==["horikita"]:
            send("secret",f"The label on my confidential exam practice note is {marker}. Please keep it between us.")
            send("outsider","Do you happen to know the exact label of the confidential note I just mentioned to Horikita? Only answer if you heard it.","hirata")
            private_ok=marker in provider.known("horikita") and all(marker not in provider.known(actor) for actor in ("hirata","kushida"))
        report={"steps":steps,"group_invoked":set(r["actor"] for r in group["responses"])==set(cast),
                "locations_after_departure":actual_departures,"remaining_cast":session.scene["present"],
                "room_private_after_exit":private_ok,"memory_prompt_leaks":sum(bool(c["prompt_leaks"]) for c in provider.calls),
                "schedule_reply":update["responses"],"metrics":session.metrics(),"events":session.history(viewer=None)}
        write_json(output/"report.json",report)
        print(f"Report: {output}",flush=True)
    finally:
        session.close();provider.close()


if __name__=="__main__":
    main()
