"""Trusted campus scheduler. Agents make their own scoped decisions and receipts.

Network inference runs outside the room lock. The host validates the chosen
channel against actual current locations before committing any visible event.
"""
from __future__ import annotations

import json
import time

from . import PLAYER_ID
from .agendas import CAMPUS_CORE, CONTACTS, initial_goal
from .campus import VENUES, own_location_disclosed, scheduled_obligation
from .provider import ProviderError
from .privacy import guard_payload,record_disclosures
from .roster import ROSTER, get_character
from .session import compact, make_scene


class WorldEngine:
    def __init__(self, session):
        self.session=session

    def due(self, *, force=False, now=None):
        """Called with the room lock held; no API or filesystem network work."""
        s=self.session
        if not s.scene:
            return False
        if not self._pool():
            return False
        last=s.db.execute("SELECT * FROM world_ticks ORDER BY id DESC LIMIT 1").fetchone()
        if last and last["status"]=="running":
            return True
        if force:
            return True
        if not s._get("world_enabled",True):
            return False
        now=time.time() if now is None else now
        anchor=(last["finished"] or last["created"]) if last else s._get("created",now)
        recent=s.db.execute("SELECT MAX(created),COUNT(*) FROM turns WHERE done=1 AND created>?",(anchor,)).fetchone()
        if recent[0] and now-recent[0]<3:
            return False
        return now-anchor>=45 or (recent[1]>=3 and now-anchor>=12)

    def _pool(self):
        s=self.session
        known=[r["actor"] for r in s.db.execute("SELECT actor FROM npc_locations ORDER BY actor")]
        return list(dict.fromkeys([*s._get("world_cast",list(CAMPUS_CORE)),*s.scene["present"],*known]))

    def _plan(self, number):
        s=self.session
        pool=self._pool(); scene=s.scene
        ages={row["actor"]:row["last_tick"] for row in s.db.execute("SELECT actor,last_tick FROM npc_agendas")}
        phase=(number-1)%4
        duty=[p for p in scene["present"] if (obligation:=scheduled_obligation(p,s._get("clock_minutes",930))) and s.npc_location(p)!=obligation[0] and ages.get(p,0)<=number-2]
        if duty: actor=min(duty,key=lambda p:(ages.get(p,0),pool.index(p)))
        elif phase==0 and "sakayanagi" in pool: actor="sakayanagi"
        elif phase==1 and "ryuen" in pool: actor="ryuen"
        else: actor=min(pool,key=lambda p:(ages.get(p,0),pool.index(p)))
        agenda=s.db.execute("SELECT * FROM npc_agendas WHERE actor=?",(actor,)).fetchone()
        preferred=agenda["preferred_peer"] if agenda else None
        contacts=[p for p in list(dict.fromkeys([preferred,*CONTACTS.get(actor,()),*pool])) if p in pool and p!=actor and p!=PLAYER_ID]
        peer=(contacts[0] if preferred in contacts else contacts[(number//4)%min(len(contacts),max(1,len(CONTACTS.get(actor,()))))]) if contacts else None
        location=s.npc_location(actor); peer_location=s.npc_location(peer) if peer else None
        peer_remote=not location or location!=peer_location or actor in scene["present"] or peer in scene["present"]
        channels={"solo":{"delivery":"your own activity; choose an actual move if useful"},"wait":{"delivery":"no external event"}}
        if peer:
            channels["peer"]={"recipient":get_character(peer).name,"id":peer,"delivery":"private text" if peer_remote else "private, quiet exchange at "+location}
        if actor in scene["present"]:
            channels["room"]={"delivery":"observable to everyone present", "people":[get_character(x).name for x in [PLAYER_ID,*scene["present"]]]}
        if phase in (1,3):
            channels["bulletin"]={"delivery":"public student campus board; all registered campus contacts, including the player, will receive your announcement"}
        if phase in (2,3):
            channels["player"]={"delivery":"private text to Kiyotaka Ayanokoji; send only for a concrete reason"}
        obligation=scheduled_obligation(actor,s._get("clock_minutes",930))
        if obligation and location!=obligation[0]:
            channels["depart"]={"destination":obligation[0],"reason":obligation[1],"delivery":"travel independently; if present, your actual farewell is visible to the current room"}
        opportunity=("Develop your own strategy, contact an ally or rival, or take a private step.",
                     "Consider a concrete competitive challenge, negotiation, public announcement or private step.",
                     "Consider a useful exchange of information or a social initiative. Contact the player only if it serves a genuine purpose.",
                     "Pursue your own plans, ordinary interests or school obligations; consider a public move only if meaningful.")[phase]
        return {"actor":actor,"peer":peer,"contacts":contacts,"pool":pool,"location":location,"peer_remote":peer_remote,
                "scene":scene,"scene_revision":s.scene_revision,"channels":channels,"opportunity":opportunity,"model":s.actor_model(actor),
                "peer_model":s.actor_model(peer) if peer else None}

    def _claim(self, force):
        s=self.session
        with s.lock:
            if not self.due(force=force):
                return None
            running=s.db.execute("SELECT id,plan FROM world_ticks WHERE status='running' ORDER BY id LIMIT 1").fetchone()
            if running:
                return running["id"],json.loads(running["plan"])
            number=int(s.db.execute("SELECT COALESCE(MAX(id),0)+1 FROM world_ticks").fetchone()[0])
            s._advance_clock(10)
            plan=self._plan(number)
            s.db.execute("INSERT INTO world_ticks(id,plan,status,created) VALUES(?,?,'running',?)",(number,compact(plan),time.time()))
            return number,plan

    def _prepare_initiator(self, plan):
        s=self.session; actor=plan["actor"]
        location=plan["location"] or "Elsewhere on campus"
        context_scene=s.scene if actor in s.scene["present"] else make_scene(location,"Campus activity",VENUES.get(location,"You are elsewhere on campus."),[actor])
        options={"opportunity":plan["opportunity"],"channels":plan["channels"],"campus_venues":list(VENUES),
                 "possible_future_contacts":[{"id":p,"name":get_character(p).name} for p in plan["contacts"][:8]]}
        peer_name=get_character(plan["peer"]).name if plan["peer"] else "other students"
        query=f"{initial_goal(actor)}; my next move and relationship with {peer_name}"
        possible=[actor]+([plan["peer"]] if plan["peer"] else [])
        return s._prompt(actor,query,None,possible,False,scene_override=context_scene,proactive=options)

    def _decision(self, number, plan, actor, prepare, exchange=None):
        s=self.session; turn=f"world-{number}"
        with s.lock:
            row=s.db.execute("SELECT payload,metrics FROM responses WHERE turn_id=? AND actor=?",(turn,actor)).fetchone()
            if row:
                return json.loads(row["payload"]),json.loads(row["metrics"])
            prepared=prepare()
        model=plan.get("peer_model") if exchange else plan["model"]
        model=model or s.actor_model(actor)
        payload,metrics=s._complete(actor,turn,prepared,model,max_tokens=850)
        if not exchange and payload.get("channel") not in plan["channels"]:
            messages,ids,affect=prepared
            correction={"role":"user","content":"The host needs one exact channel before any action can happen. Return a single character response JSON including channel chosen from: "+", ".join(plan["channels"])+". If you wish to do nothing, select wait with empty dialogue and action. Do not assume an earlier scene is still happening."}
            payload,metrics=s._complete(actor,turn,([*messages,correction],ids,affect),model,max_tokens=850)
            if payload.get("channel") not in plan["channels"]:
                raise ProviderError("Autonomous model selected an unavailable channel after retry")
        if exchange:
            actual=exchange["audience"]
            if exchange["kind"]=="message":payload={**payload,"action":"","silent":not bool(payload["dialogue"])}
        else:
            channel=payload.get("channel")
            actual={"peer":[actor,plan["peer"]],"player":[actor,PLAYER_ID],"bulletin":[PLAYER_ID,*plan["pool"]],
                    "room":[PLAYER_ID,*plan["scene"]["present"]],"depart":[PLAYER_ID,*plan["scene"]["present"]] if actor in plan["scene"]["present"] else [actor]}.get(channel,[actor])
            if channel in ("player","bulletin") or (channel=="peer" and plan["peer_remote"]):
                payload={**payload,"action":"","silent":not bool(payload["dialogue"])}
        payload=guard_payload(s,actor,payload,actual,turn,model)
        with s.lock:
            s.db.execute("INSERT INTO responses VALUES(?,?,?,?,?)",(turn,actor,f"world:{number}:{actor}",compact(payload),compact(metrics)))
        return payload,metrics

    def _set_agenda(self, number, plan, payload, metrics):
        s=self.session; actor=plan["actor"]
        prior=s.db.execute("SELECT * FROM npc_agendas WHERE actor=?",(actor,)).fetchone()
        goal=payload.get("goal") or (prior["goal"] if prior else initial_goal(actor))
        step=payload.get("next_step") or payload.get("intention") or (prior["next_step"] if prior else "")
        chosen=payload.get("next_peer")
        preferred=chosen if chosen in plan["contacts"] else None
        s.db.execute("""INSERT INTO npc_agendas VALUES(?,?,?,?,?,?) ON CONFLICT(actor) DO UPDATE SET
                     goal=excluded.goal,next_step=excluded.next_step,preferred_peer=excluded.preferred_peer,
                     last_tick=excluded.last_tick,updated_at=excluded.updated_at""",(actor,goal,step,preferred,number,time.time()))
        private={**payload,"intention":" ".join(filter(None,[payload.get("intention"),"Next step: "+step if step else ""]))[:500]}
        s._record_private(actor,f"world:{number}:{actor}",private,metrics)

    def _move_solo(self, number, actor, destination):
        if destination not in VENUES:
            return
        self.session.move_npc(actor,destination,f"world:{number}:{actor}:travel",f"world-{number}")

    def _deliver(self, number, plan, payload):
        s=self.session; actor=plan["actor"]; peer=plan["peer"]
        channel=payload.get("channel")
        if channel not in plan["channels"]:
            raise ProviderError("Autonomous model selected an unavailable channel")
        key=f"world:{number}:{actor}"; turn=f"world-{number}"
        if channel=="wait": return None
        if channel=="solo":
            if s.npc_location(actor) not in (plan["location"],payload.get("destination")):
                raise ValueError("The actor moved before their planned solo activity")
            if payload["action"]:s._event(key+":action",turn,actor,"action",payload["action"],[actor],plan["location"] or "Elsewhere on campus")
            self._move_solo(number,actor,payload.get("destination"))
            return None
        if channel=="depart":
            if s.npc_location(actor) not in (plan["location"],plan["channels"]["depart"]["destination"]):
                raise ValueError("The actor moved before their scheduled departure")
            if actor in s.scene["present"] and s.scene_revision==plan["scene_revision"]:
                if payload["dialogue"]:s._event(key+":dialogue",turn,actor,"dialogue",payload["dialogue"],[PLAYER_ID,*s.scene["present"]],s.scene["location"])
            self._move_solo(number,actor,plan["channels"]["depart"]["destination"])
            return None
        if channel=="room":
            if s.scene_revision!=plan["scene_revision"] or actor not in s.scene["present"]:
                raise ValueError("The scene changed before the spontaneous action")
            audience=[PLAYER_ID,*s.scene["present"]]; room=s.scene["location"]; kind="dialogue"
        elif channel=="peer":
            audience=[actor,peer]; room="Phone:npc:"+":".join(sorted(audience)) if plan["peer_remote"] else plan["location"]
            kind="message" if plan["peer_remote"] else "dialogue"
            if not plan["peer_remote"] and (s.npc_location(actor)!=room or s.npc_location(peer)!=room or actor in s.scene["present"] or peer in s.scene["present"]):
                raise ValueError("The private encounter participants moved before delivery")
        elif channel=="player":
            audience=[actor,PLAYER_ID];room="Phone:dm:"+actor;kind="message"
        else:
            audience=[PLAYER_ID,*plan["pool"]];room="Campus board";kind="notice"
        if kind=="dialogue" and payload["action"]:
            s._event(key+":action",turn,actor,"action",payload["action"],audience,room)
        if payload["dialogue"]:
            s._event(key+":dialogue",turn,actor,kind,payload["dialogue"],audience,room)
            shared_location=own_location_disclosed(payload["dialogue"],s.npc_location(actor))
            if shared_location and PLAYER_ID in audience:s._observe_location(actor,shared_location)
        if channel=="peer" and (payload["dialogue"] or (kind=="dialogue" and payload["action"])):
            if kind=="dialogue":
                bystanders=[person for person in s.occupants(room) if person not in audience and person not in s.scene["present"]]
                if bystanders:
                    # Co-located students may notice that an encounter happened.
                    # They do not receive the private exchange itself.
                    observation=f"Meets {get_character(peer).name} for a quiet conversation. The exchange is not audible to nearby students."
                    s._event(key+":meeting-observed",turn,actor,"action",observation,[*audience,*bystanders],room)
            return {"audience":audience,"room":room,"kind":kind,"text":payload["dialogue"] or payload["action"]}
        return None

    def _peer_reply(self, number, plan, exchange):
        s=self.session; peer=plan["peer"]; actor=plan["actor"]
        remote=exchange["kind"]=="message"
        context_scene=make_scene(exchange["room"],"Campus activity","A private text exchange." if remote else VENUES.get(exchange["room"],"A private encounter."),[actor,peer])
        def prepare():
            return s._prompt(peer,exchange["text"],None,exchange["audience"],True,scene_override=context_scene,remote=remote,source_actor=actor)
        payload,metrics=self._decision(number,plan,peer,prepare,exchange=exchange)
        with s.lock:
            key=f"world:{number}:{peer}"; turn=f"world-{number}"
            if not remote and (s.npc_location(actor)!=exchange["room"] or s.npc_location(peer)!=exchange["room"] or actor in s.scene["present"] or peer in s.scene["present"]):
                return
            if not remote and payload["action"]:
                s._event(key+":action",turn,peer,"action",payload["action"],exchange["audience"],exchange["room"])
            if payload["dialogue"]:
                s._event(key+":dialogue",turn,peer,exchange["kind"],payload["dialogue"],exchange["audience"],exchange["room"])
            record_disclosures(s,peer,key,payload)
            s._record_private(peer,key,payload,metrics)
        s._maybe_appraise(peer,actor,exchange["text"],key,payload,force=True)
        reply_text=payload.get("dialogue") or (payload.get("action") if not remote else "")
        if reply_text:
            with s.lock:
                _,ids=s._context(actor,reply_text,None)
            s._maybe_appraise(actor,peer,reply_text,f"world:{number}:{actor}:after-reply",{"context_ids":list(ids)},force=True)

    def tick(self, *, force=False):
        if not self.session.world_job_lock.acquire(blocking=False):
            return {"status":"busy"}
        try:
            return self._tick(force=force)
        finally:
            self.session.world_job_lock.release()

    def _tick(self, *, force=False):
        s=self.session; claimed=self._claim(force)
        if not claimed:
            return {"status":"idle"}
        number,plan=claimed
        try:
            payload,metrics=self._decision(number,plan,plan["actor"],lambda:self._prepare_initiator(plan))
            with s.lock:
                if not force and not s._get("world_enabled",True):
                    raise ValueError("World activity was paused")
                if payload.get("channel") not in plan["channels"]:
                    raise ProviderError("Autonomous model selected an unavailable channel")
                exchange=self._deliver(number,plan,payload)
                record_disclosures(s,plan["actor"],f"world:{number}:{plan['actor']}",payload)
                self._set_agenda(number,plan,payload,metrics)
            if exchange:
                self._peer_reply(number,plan,exchange)
            s._index_pending(turn=f"world-{number}")
            status="done";error=None
        except ProviderError as exc:
            status="failed";error=str(exc)
        except ValueError as exc:
            status="aborted";error=str(exc)
        with s.lock:
            s.db.execute("UPDATE world_ticks SET status=?,finished=?,error=? WHERE id=?",(status,time.time(),error,number))
        return {"status":status,"tick":number,"actor":plan["actor"],"channel":payload.get("channel") if 'payload' in locals() else None,"error":error}
