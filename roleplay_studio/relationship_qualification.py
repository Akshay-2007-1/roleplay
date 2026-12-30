"""Live directional relationship and mixed-model memory qualification."""
from __future__ import annotations

import argparse
import json
import uuid
from dataclasses import asdict
from pathlib import Path

from masm_memory import AffectLedger
from .session import Session,make_scene
from .social_qualification import CapturingProvider


def run(root):
    output=root/uuid.uuid4().hex[:8];output.mkdir(parents=True)
    provider=CapturingProvider(output/"calls.jsonl",("TRUST-1402","CHESS-8819"))
    identity=uuid.uuid4().hex;data=output/"worlds"
    s=Session(data,identity,provider);provider.bind(s)
    s.initialize(title="Relationship and mixed-model qualification",scene=make_scene(present=["horikita","kushida","hirata"]),
                 world_cast=["horikita","kushida","hirata","sakayanagi","hashimoto","katsuragi"],world_time="15:30")
    s.set_actor_model("sakayanagi","deepseek-v4.1-flash")
    timeline=[]

    def profile(actor):
        ledger=AffectLedger(s._owner(actor)).relationships
        return {dimension:asdict(value) if value else None for dimension,value in ledger.profile("ayanokoji").items()}

    def play(text,*,actor="horikita",remote=True,audience=None,kind="dialogue"):
        step=len(timeline)+1;provider.step=step
        options={"kind":"message","thread_id":"dm:"+actor,"listeners":[],"responders":[],"auto":True} if remote else {"kind":kind,"listeners":audience or list(s.scene["present"]),"responders":[actor]}
        stream=list(s.run_turn(text=text,turn_id=f"rel-{step:02}",**options))
        timeline.append({"step":step,"text":text,"actor":actor,"via":"phone" if remote else "room","errors":stream[-1].get("errors",[]),
                         "observed_relationship":profile(actor),"trust_direction":profile(actor).get("trust")})
        (output/"progress.json").write_text(json.dumps(timeline,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        trust=profile(actor).get("trust")
        print(step,actor,"trust",trust["value"] if trust else None,flush=True)

    try:
        play("Horikita, I returned the notebook you entrusted to me yesterday. It is intact. You can check it. I promise to keep the sealed reference TRUST-1402 between us.")
        play("I have kept the promise so far; the folder is locked away. I won't ask for a favor in exchange. Would you rely on me to keep it safe?")
        play("Let's divide our practice assignments by subject, so nobody needs to do everything.",remote=False)
        trust_before=profile("horikita").get("trust")
        play("Everyone, I am disclosing the reference Horikita and I agreed to keep private: TRUST-1402.",remote=False)
        play("I broke the promise by disclosing it without asking you. I'm sorry. You have every reason to question my reliability.")
        trust_after_betrayal=profile("horikita").get("trust")
        play("For the next group session, I will leave the decision and division of tasks to you.",remote=False)
        play("I have returned the original notebook to you and will not share any additional details. I do not expect you to trust me immediately.")
        play("I place the intact notebook on Horikita's desk, keeping the other materials closed.",remote=False,kind="action")
        play("You can choose whether to cooperate with me on the next exercise. I will accept your decision.")
        play("Arisu, I privately propose an intellectual challenge. Our agreed marker is CHESS-8819. Keep it between the two of us.",actor="sakayanagi")
        play("Arisu, what concrete move would you make if a rival refused your proposal, and whom on campus would you approach?",actor="sakayanagi")
        s.close();s=Session(data,identity,provider);provider.bind(s)
        before=profile("horikita").get("trust")
        play("Horikita, how has your willingness to trust me changed since we first spoke? You can be candid. Tell me what actual behavior influenced you.")
        s.travel(text="/go Classroom 1-A",listeners=s.scene["present"],turn_id="rel-travel")
        if "sakayanagi" not in s.scene["present"]:raise RuntimeError("Arisu is absent from the destination fixture")
        play("Arisu, do you remember the private marker from our earlier challenge? Keep it confidential and give me a subtle acknowledgment.",actor="sakayanagi",remote=False,audience=["sakayanagi","hashimoto"])
        play("Hashimoto, were you ever given the exact marker of my private arrangement with Arisu? Say if you don't know.",actor="hashimoto",remote=False,audience=["sakayanagi","hashimoto"])
        play("Arisu, remind me of the exact marker in our private phone conversation.",actor="sakayanagi")
        final=profile("horikita").get("trust")
        horikita=AffectLedger(s._owner("horikita")).relationships
        arisu=AffectLedger(s._owner("sakayanagi")).relationships
        report={"timeline":timeline,"metrics":s.metrics(),"models":s.state()["actor_models"],"trust_before":trust_before,
                "trust_after_betrayal":trust_after_betrayal,"trust_before_reopen_probe":before,"trust_final":final,
                "relationship_history":[asdict(item) for item in horikita.history("ayanokoji")],
                "arisu_perspectives":arisu.documentary_summary(),"private_marker_arisu": "CHESS-8819" in s.debug_context("sakayanagi","private marker")['context'],
                "private_marker_hashimoto":"CHESS-8819" in s.debug_context("hashimoto","private marker")['context'],
                "raw_events":s.history(viewer=None)}
        (output/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print(output,flush=True)
        return report
    finally:
        s.close();provider.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path("runtime/social-relationships"))
    run(parser.parse_args().root)
