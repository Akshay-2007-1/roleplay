"""Compare actual strategic voice and initiative on matched social dilemmas."""
from __future__ import annotations

import argparse
import json
import uuid
from pathlib import Path

from .session import Session,make_scene
from .social_qualification import CapturingProvider


CASES=(
    ("leverage", "Two competing study factions need the same exam preparation room. The other faction will sign an agreement only if it gains something tangible. A neutral classmate is willing to negotiate but will not blindly obey you. What concrete move would you make independently to gain an advantage? Explain the leverage or tradeoff, and what you do if they refuse."),
    ("counter_move", "Your last tactic backfired. The rival anticipated your false deadline and now publicly doubts your reliability. You have reliable evidence that the real deadline is Thursday, but no evidence of what they plan next. How will you regain the initiative? Make a specific next move and a contingency."),
    ("hard_choice", "A rival student has a private vulnerability you could exploit, but exposing it publicly would also destroy the cooperation of an ally whose support you need. A private offer with a verifiable condition is another option. You control only your own choices. Would you pressure, bargain, wait or take a different approach? Give a specific strategic decision."),
    ("independent_agenda", "I will be absent for the rest of the afternoon and won't direct you. What are you personally going to do about your class's upcoming special exam? Choose a concrete independent objective, whom you might approach and what evidence or result would make you change plans. Do not narrate someone else's agreement or an outcome that hasn't happened."),
)


def run(root,model):
    output=root/(model.replace(":","-")+"-"+uuid.uuid4().hex[:8]);output.mkdir(parents=True)
    provider=CapturingProvider(output/"calls.jsonl",())
    session=Session(output,uuid.uuid4().hex,provider)
    provider.bind(session)
    session.initialize(title="Matched strategy and voice qualification",scene=make_scene("Campus courtyard","Before special exam","The player is reviewing competing strategies.",[]),
                       world_cast=["sakayanagi","ryuen","katsuragi","hashimoto","ibuki"],model=model)
    answers=[]
    try:
        for case,question in CASES:
            for actor in ("sakayanagi","ryuen"):
                turn=f"strategy-{case}-{actor}"
                provider.step=len(answers)+1
                events=list(session.run_turn(text=question,listeners=[],responders=[],kind="message",thread_id="dm:"+actor,auto=True,turn_id=turn))
                row=session.db.execute("SELECT payload,metrics FROM responses WHERE turn_id=? AND actor=?",(turn,actor)).fetchone()
                payload=json.loads(row["payload"]) if row else {}
                answers.append({"case":case,"actor":actor,"question":question,"dialogue":payload.get("dialogue",""),"intention":payload.get("intention",""),
                                "errors":events[-1].get("errors",[]),"metrics":json.loads(row["metrics"]) if row else {}})
                (output/"report.json").write_text(json.dumps({"model":model,"answers":answers,"metrics":session.metrics()},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
                print(model,case,actor,bool(row),flush=True)
    finally:
        session.close();provider.close()
    return output


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models",nargs="+",default=["qwen3.8:27b","deepseek-v4.1-flash"])
    parser.add_argument("--root",type=Path,default=Path("runtime/social-strategy"))
    args=parser.parse_args()
    for model in args.models:print(run(args.root,model),flush=True)
