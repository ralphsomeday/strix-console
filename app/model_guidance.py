"""Read-only, source-labelled guidance. No scraped content is executed."""
import asyncio,base64,csv,hashlib,io,re,time
import httpx
_cache = None
_attempt = 0
_lock = asyncio.Lock()
SUPPORTED = {"openrouter","vercel_ai_gateway","openai","anthropic","deepseek","moonshot"}
async def guidance():
    global _cache,_attempt
    async with _lock:
        if _attempt and time.time()-_attempt < 3600:
            return _cache or {"available":False,"checked_at":None,"picks":[],"benchmarks":[],"stale":True}
        _attempt=time.time()
        try:
            async with httpx.AsyncClient(timeout=8,trust_env=False,follow_redirects=False) as c:
                release=await c.get("https://api.github.com/repos/usestrix/strix/releases/latest",headers={"Accept":"application/vnd.github+json"})
                release.raise_for_status();tag=release.json()["tag_name"]
                if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+",tag):raise ValueError("Not a stable app release")
                source="https://api.github.com/repos/usestrix/strix/contents/docs/llm-providers/overview.mdx?ref="+tag
                doc=await c.get(source);doc.raise_for_status()
                if len(doc.content)>200000:raise ValueError("Oversized guide")
                picks=[]
                text=base64.b64decode(doc.json()["content"],validate=False).decode("utf-8")
                for line in text.splitlines():
                    if not line.startswith("|"):continue
                    cells=[x.strip() for x in line.strip("|").split("|")]
                    if len(cells)!=3:continue
                    match=re.fullmatch(r"`([a-z_]+)/([A-Za-z0-9_.:/@-]+)`",cells[2])
                    if not match or match[1] not in SUPPORTED:continue
                    name=re.sub(r"\([^)]*\)","",cells[0]).strip()[:80]
                    category="recommended" if "recommended" in cells[0].lower() else "light" if any(w in name.lower() for w in ("flash","mini","haiku","small")) else "deep"
                    picks.append({"name":name,"provider":match[1],"model":match[2],"category":category})
                if not picks:raise ValueError("Unrecognized guide")
                benchmarks=[];benchmark_status="unavailable"
                try:
                    response=await c.get("https://cybench.github.io/data/leaderboard.csv");response.raise_for_status()
                    if len(response.content)>200000:raise ValueError("Oversized benchmark")
                    for row in list(csv.DictReader(io.StringIO(response.text)))[:300]:
                        try:score=float(row['End-to-End % Solved']);count=int(row['Count'])
                        except (ValueError,KeyError):continue
                        if 0<=score<=100 and 0<count<=1000:
                            benchmarks.append({"name":re.sub(r"[^A-Za-z0-9 .+_-]","",row['Model'])[:80].strip(),"score":score,"tasks":count})
                    benchmarks=sorted(benchmarks,key=lambda x:x['score'],reverse=True)[:3]
                    benchmark_status="fresh"
                except (httpx.HTTPError,ValueError):pass
            checked=time.time();fingerprint=hashlib.sha256(str(picks).encode()).hexdigest()[:16]
            _cache={"available":True,"checked_at":checked,"stale":False,"source_version":tag,"source_url":"https://github.com/usestrix/strix/blob/"+tag+"/docs/llm-providers/overview.mdx","picks":picks,"fingerprint":fingerprint,"benchmarks":benchmarks,"benchmark_status":benchmark_status,"benchmark_url":"https://cybench.github.io/"}
        except (httpx.HTTPError,ValueError,KeyError):
            if _cache:_cache={**_cache,"stale":True}
        return _cache or {"available":False,"checked_at":None,"picks":[],"benchmarks":[],"stale":True}
