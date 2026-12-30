"""Cache public, catalog-linked portraits locally without vendoring artwork."""
from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from urllib.parse import urlsplit
from concurrent.futures import ThreadPoolExecutor

import httpx

from .roster import ROSTER

IMAGE_TYPES={"image/webp":"webp","image/png":"png","image/jpeg":"jpg"}
HOSTS={"you-zitsu.com","s4.anilist.co","s.anilist.co"}


def get_avatar(root:Path,actor:str):
    profile=ROSTER.get(actor)
    if not profile or not profile.avatar:return None
    url=profile.avatar
    parts=urlsplit(url)
    if parts.scheme!="https" or parts.hostname not in HOSTS:return None
    root.mkdir(parents=True,exist_ok=True)
    stem=f"{actor}-{hashlib.sha256(url.encode()).hexdigest()[:12]}"
    for media,ext in IMAGE_TYPES.items():
        path=root/f"{stem}.{ext}"
        if path.is_file():return path,media
    try:
        with httpx.Client(timeout=12,follow_redirects=False) as client:
            response=client.get(url);response.raise_for_status()
        media=response.headers.get("content-type","").split(";")[0].lower()
        ext=IMAGE_TYPES.get(media)
        if not ext or not response.content or len(response.content)>3_000_000:return None
        path=root/f"{stem}.{ext}"
        temporary=root/f"{stem}.{uuid.uuid4().hex}.tmp"
        temporary.write_bytes(response.content);temporary.replace(path)
        return path,media
    except (httpx.HTTPError,OSError,ValueError):return None


def prefetch(root:Path,workers=8):
    actors=[c.id for c in ROSTER.values() if c.avatar]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results=list(pool.map(lambda actor:get_avatar(root,actor),actors))
    return {"listed":len(actors),"cached":sum(x is not None for x in results),
            "missing":[actor for actor,result in zip(actors,results) if result is None]}


if __name__=="__main__":
    import argparse,json
    parser=argparse.ArgumentParser();parser.add_argument("--directory",type=Path,default=Path("runtime/studio/avatars"));args=parser.parse_args()
    print(json.dumps(prefetch(args.directory),indent=2))
