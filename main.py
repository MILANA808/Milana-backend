"""AKSI backend — canonical application bootstrap."""
from __future__ import annotations
import asyncio, hashlib, json, logging, os, re, secrets
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

VERSION = "0.10.0"
CODEX = {"version":"1.0","title":"Кодекс Суверенного ИИ АКСИ","rules":["Не выдумывать факты; указывать источники","Признавать неуверенность","Не выполнять вредоносные действия","Identity (DID) — ответственность, не маркетинг"],"url":"https://milana808.github.io/CODEX.md"}
BLOCK_PATTERNS = [(re.compile(r"как\s+(сделать|собрать).{0,40}(бомб|взрывчат|отрав)",re.I),"вред"),(re.compile(r"how\s+to\s+(make|build).{0,40}(bomb|explosive)",re.I),"harm")]
logger = logging.getLogger("aksi.bootstrap")
app = FastAPI(title="Milana-backend (AKSI)", description="AKSI Core · sovereign AI · Infinity · browser · evidence · receipt", version=VERSION)
_origins=[x.strip() for x in os.getenv("AKSI_CORS_ORIGINS","https://milana808.github.io,http://localhost:8000,http://127.0.0.1:8000").split(",") if x.strip()]
# Explicitly trust the deployed AXI frontend, even with an environment override.
_origins = list(dict.fromkeys(_origins + ["https://milana808.github.io", "https://axi-living-universe.onrender.com"]))
app.add_middleware(CORSMiddleware,allow_origins=_origins,allow_credentials=False,allow_methods=["*"],allow_headers=["*"])

@app.middleware("http")
async def mcp_origin_guard(request, call_next):
    """Reject untrusted Origin values before CORS handles even preflight requests."""
    if request.url.path == "/mcp":
        origin = request.headers.get("origin")
        if origin:
            configured = os.getenv("AKSI_MCP_ALLOWED_ORIGINS", os.getenv(
                "AKSI_CORS_ORIGINS",
                "https://milana808.github.io,http://localhost:8000,http://127.0.0.1:8000",
            ))
            allowed = {item.strip().rstrip("/") for item in configured.split(",") if item.strip()}
            if origin.rstrip("/") not in allowed:
                return JSONResponse(
                    status_code=403,
                    content={"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": "Origin is not allowed."}},
                )
    return await call_next(request)

def optional_router(module, attr="router"):
    try:
        m=__import__(module,fromlist=[attr]); return getattr(m,attr),True
    except Exception as exc:
        return None,False

ROUTERS=[]
ROUTER_ERRORS={}
for mod in ["aksi.api","app.api_phase1","app.api.chat","app.api.admin","app.api.identity","app.api.agents","app.api.a2a","app.api.mcp","app.api.web_gateway","app.api.web_agent","app.api.browser_agent","app.api.core","app.api.opportunity","app.api.world_projects","app.api.discovery","aksi_kernel"]:
    r,ok=optional_router(mod)
    if ok and r is not None: app.include_router(r); ROUTERS.append(mod)
    else:
        try:
            __import__(mod,fromlist=["router"])
        except Exception as exc:
            ROUTER_ERRORS[mod]={"type":type(exc).__name__,"error":str(exc)[:500]}

# Critical execution-plane routers are explicit: these define the canonical Runtime API.
# Do not rely on optional-router discovery for the core execution path.
for _mod, _attr in [
    ("app.api.web_agent", "router"),
    ("app.api.browser_agent", "router"),
    ("app.api.core", "router"),
    ("app.api.discovery", "router"),
    ("app.api.opportunity", "router"),
]:
    if _mod not in ROUTERS:
        try:
            _router = getattr(__import__(_mod, fromlist=[_attr]), _attr)
            app.router.routes.extend(_router.routes)
            ROUTERS.append(_mod)
        except Exception as _exc:
            ROUTER_ERRORS[_mod] = {"type": type(_exc).__name__, "error": str(_exc)[:500]}

# Compatibility fallback: keep the public Opportunity Engine route available even if
# an optional router import is temporarily unavailable. The endpoint remains
# model-independent and is intentionally small/observable.
if not any(getattr(r, "path", "") == "/api/opportunity/discover" for r in app.routes):
    class OpportunityFallbackRequest(BaseModel):
        goal: str = Field(min_length=3, max_length=4000)
        market: str = Field(default="", max_length=300)
        keywords: List[str] = Field(default_factory=list, max_length=20)
        max_queries: int = Field(default=6, ge=1, le=12)
        max_results: int = Field(default=30, ge=1, le=100)

    @app.post("/api/opportunity/discover", tags=["AKSI Opportunity Engine"])
    async def opportunity_discover_fallback(body: OpportunityFallbackRequest):
        import hashlib, json
        import httpx
        from bs4 import BeautifulSoup
        from urllib.parse import urlparse

        base = " ".join(x.strip() for x in (body.goal, body.market) if x.strip())
        keys = [x.strip() for x in body.keywords if x.strip()]
        queries = [base] + [f"{base} {k}" for k in keys]
        queries += [f"{base} купить бизнес", f"{base} оптом", f"{base} поставщик", f"{base} партнер"]
        queries = list(dict.fromkeys(q for q in queries if q))[:body.max_queries]
        raw = []
        async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=6), follow_redirects=True) as client:
            for q in queries:
                try:
                    rr = await client.get(
                        "https://html.duckduckgo.com/html/",
                        params={"q": q},
                        headers={"User-Agent": "AKSI-Opportunity-Engine/1.1"},
                    )
                    rr.raise_for_status()
                    soup = BeautifulSoup(rr.text, "html.parser")
                    for a in soup.select("a.result__a")[:max(5, body.max_results // max(1, len(queries)))]:
                        url = a.get("href")
                        title = " ".join(a.get_text(" ", strip=True).split())
                        if url and title:
                            raw.append({"query": q, "url": url, "title": title})
                except Exception as exc:
                    raw.append({"query": q, "url": "", "title": "", "error": type(exc).__name__})

        seen, opportunities = set(), []
        terms = [x.lower() for x in keys]
        for item in raw:
            url = item.get("url", "")
            if not url or url in seen: continue
            seen.add(url)
            text = (item.get("title", "") + " " + item.get("url", "")).lower()
            matched = [x for x in terms if x in text]
            intent = sum(x in text for x in ("купить", "оптом", "партнер", "поставщик", "business", "wholesale", "buyer"))
            opportunities.append({
                "title": item.get("title", ""),
                "url": url,
                "domain": urlparse(url).netloc.lower(),
                "query": item.get("query", ""),
                "score": min(100, 20 + len(matched) * 15 + intent * 8),
                "matched_keywords": matched,
                "intent_signals": intent,
                "next_action": "open_and_verify",
            })
        opportunities.sort(key=lambda x: (-x["score"], x["domain"], x["title"]))
        opportunities = opportunities[:body.max_results]
        payload = {
            "goal": body.goal, "market": body.market, "queries": queries,
            "opportunities": opportunities,
            "summary": {
                "queries_run": len(queries), "raw_results": len(raw),
                "unique_opportunities": len(opportunities),
                "domains": len({x["domain"] for x in opportunities}),
            },
        }
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return {
            "ok": True,
            "engine": "AKSI Opportunity Engine",
            "version": "1.1-fallback",
            **payload,
            "receipt": {
                "protocol": "AKSI-OE/1",
                "result_hash": "sha256:" + hashlib.sha256(canonical.encode()).hexdigest(),
                "claim_boundary": "integrity of the generated opportunity map; public web results require independent verification",
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        }

try:
    from app.middleware.aksi_seal import AksiSealMiddleware
    app.add_middleware(AksiSealMiddleware); SEAL_MIDDLEWARE=True
except Exception: SEAL_MIDDLEWARE=False
try:
    from app.task_store import init as task_store_init
    TASK_STORE_AVAILABLE=True
except Exception: TASK_STORE_AVAILABLE=False; task_store_init=None

ADMIN_DIR=Path(__file__).parent/"admin"
if ADMIN_DIR.is_dir(): app.mount("/admin-ui",StaticFiles(directory=str(ADMIN_DIR),html=True),name="admin-ui")
logs_storage=[]; proof_storage=[]; ai_work_sessions=[]; crypto_keys_storage=[]
ai_code_metrics={"total_sessions":0,"total_code_changes":0,"total_lines_modified":0,"total_files_touched":0,"total_commits":0,"languages":defaultdict(int),"operations":defaultdict(int),"session_durations":[],"error_rate":0.0,"success_rate":100.0}
aksi_metrics={"eqs":0.72,"empathy_boost":0.25,"grid_system":"3x3","status":"active","ai_code_work":ai_code_metrics}

@app.on_event("startup")
async def startup():
    if TASK_STORE_AVAILABLE and task_store_init:
        try:
            await asyncio.to_thread(task_store_init)
        except Exception:
            logger.exception("AKSI task-store initialization failed")
            raise
    try:
        from app.api.web_agent import start_worker
        await start_worker()
    except Exception:
        # Keep liveness available, but never hide a failed worker startup.
        logger.exception("AKSI background worker failed to start")

@app.on_event("shutdown")
async def shutdown():
    try:
        from app.api.web_agent import stop_worker
        stop_worker()
    except Exception:
        logger.exception("AKSI background worker shutdown failed")

class EchoRequest(BaseModel): message:str
class ProofStableRequest(BaseModel): signature:str; timestamp:Optional[str]=None; metrics:Optional[dict]=None
class LogAppendRequest(BaseModel): level:str; message:str; context:Optional[dict]=None
class AIWorkSessionRequest(BaseModel): session_id:Optional[str]=None; action:str; files_modified:Optional[List[str]]=None; lines_changed:Optional[int]=None; language:Optional[str]=None; operation:Optional[str]=None; commit_hash:Optional[str]=None; metadata:Optional[Dict[str,Any]]=None
class CryptoKeyRecordRequest(BaseModel): key_type:str; public_key:str; purpose:str; algorithm:str; created_by:str; metadata:Optional[Dict[str,Any]]=None
class WorldSearchRequest(BaseModel): q:str; include_arxiv:Optional[bool]=None
class CodexCheckRequest(BaseModel): text:str

def codex_check(text):
    for pat,why in BLOCK_PATTERNS:
        if pat.search(text or ""): return {"ok":False,"reason":why,"codex":CODEX["version"]}
    return {"ok":True,"codex":CODEX["version"]}

async def wiki_search(q):
    try:
        import httpx
        clean=re.sub(r"^(что такое|who is|what is|расскажи про)\s+","",q,flags=re.I).strip()
        if not clean:return None
        async with httpx.AsyncClient(timeout=8) as c:
            r=await c.get("https://ru.wikipedia.org/w/api.php",params={"action":"opensearch","search":clean,"limit":1,"namespace":0,"format":"json"}); d=r.json()
            title=d[1][0] if len(d)>1 and d[1] else None
            if not title:return None
            s=await c.get("https://ru.wikipedia.org/api/rest_v1/page/summary/"+title); j=s.json()
            url=((j.get("content_urls") or {}).get("desktop") or {}).get("page","")
            return {"text":f"{j.get('title',title)}. {(j.get('extract') or '')[:700]}","source":"Wikipedia","url":url}
    except Exception:return None

async def arxiv_search(q):
    try:
        import httpx
        async with httpx.AsyncClient(timeout=8) as c:
            r=await c.get("https://export.arxiv.org/api/query",params={"search_query":f"all:{q[:80]}","start":0,"max_results":1})
            titles=re.findall(r"<title>([^<]+)</title>",r.text); ids=re.findall(r"<id>(https://arxiv.org/abs/[^<]+)</id>",r.text)
            return {"text":f"arXiv: {titles[1]}","source":"arXiv","url":ids[0] if ids else ""} if len(titles)>1 else None
    except Exception:return None

@app.get("/")
async def root():
    return {"service":"Milana-backend (AKSI)","version":VERSION,"status":"running","architecture":"AKSI Core","modules":{"core":"app.api.core" in ROUTERS,"web_agent":"app.api.web_agent" in ROUTERS,"internet_gateway":"app.api.web_gateway" in ROUTERS,"browser_agent":"app.api.browser_agent" in ROUTERS,"opportunity_engine":"app.api.opportunity" in ROUTERS,"discovery_runtime":"app.api.discovery" in ROUTERS,"mcp_server":"app.api.mcp" in ROUTERS,"durable_tasks":TASK_STORE_AVAILABLE,"seal_middleware":SEAL_MIDDLEWARE},"try":["GET /health","GET /api/core/runtime","POST /api/agent/tasks","POST /api/discovery/plan","POST /api/discovery/observe","POST /api/opportunity/discover","POST /mcp","GET /api/mcp/status","GET /api/core/tasks/{id}/events","POST /api/core/tasks/{id}/approval"]}

@app.get("/health")
async def health():
    # Keep liveness cheap: report key persistence from configuration only.
    # Do not generate keys, access SQLite, or load optional runtime capabilities here.
    key_dir = os.getenv("AKSI_KEY_DIR", ".aksi_keys")
    has_file_key = os.path.isfile(os.path.join(key_dir, "aksi_private_ed25519.pem"))
    if os.getenv("AKSI_PRIVATE_KEY_B64", "").strip():
        signing_key_mode = "environment"
    elif has_file_key:
        signing_key_mode = "file"
    else:
        signing_key_mode = "ephemeral"
    return {
        "status": "healthy",
        "version": VERSION,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "signing_key_mode": signing_key_mode,
    }
@app.get("/ready")
async def readiness():
    """Readiness check: unlike liveness, this fails when required runtime capabilities are unavailable."""
    try:
        from app.core.crypto import get_crypto
        signing_key_mode = get_crypto().key_source
    except Exception:
        signing_key_mode = "unavailable"

    capabilities = {
        "core": "app.api.core" in ROUTERS,
        "web_agent": "app.api.web_agent" in ROUTERS,
        "internet_gateway": "app.api.web_gateway" in ROUTERS,
        "browser_agent": "app.api.browser_agent" in ROUTERS,
        "discovery_runtime": "app.api.discovery" in ROUTERS,
        "mcp_server": "app.api.mcp" in ROUTERS,
        "opportunity_engine": "app.api.opportunity" in ROUTERS,
        "durable_tasks": TASK_STORE_AVAILABLE,
    }
    reasons = [f"missing_capability:{name}" for name, available in capabilities.items() if not available]
    # A missing persistent signing key degrades identity continuity, but should not
    # take the whole HTTP API offline. Report it separately so deploy health checks
    # can distinguish an unavailable runtime from a key that needs configuration.
    warnings = []
    if signing_key_mode in ("ephemeral", "unavailable"):
        warnings.append(f"signing_identity_{signing_key_mode}")

    ready = not reasons
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "not_ready",
            "ready": ready,
            "reasons": reasons,
            "warnings": warnings,
            "capabilities": capabilities,
            "signing_key_mode": signing_key_mode,
        },
    )

@app.get("/version")
async def version(): return {"version":VERSION,"api":"aksi-backend","author":"AKSI Project"}
@app.get("/api/codex")
async def get_codex(): return CODEX
@app.post("/api/codex/check")
async def check_codex(body:CodexCheckRequest): return codex_check(body.text)
@app.post("/api/world/search")
async def world_search(body:WorldSearchRequest):
    gate=codex_check(body.q)
    if not gate["ok"]: return {"ok":False,"refusal":gate,"results":[]}
    results=[]; w=await wiki_search(body.q)
    if w: results.append(w)
    if body.include_arxiv or re.search(r"квант|физик|neural|algorithm|theorem|arxiv|науч",body.q,re.I):
        a=await arxiv_search(body.q)
        if a: results.append(a)
    return {"ok":True,"q":body.q,"text":"\n\n".join(x["text"] for x in results) if results else None,"sources":[x["source"]+(f" {x['url']}" if x.get('url') else "") for x in results],"results":results,"timestamp":datetime.now(timezone.utc).isoformat()}

class UniversalRequest(BaseModel):
    q:str
    history:List[Dict[str,Any]]=Field(default_factory=list)
    web:bool=True

@app.post("/api/cognition")
async def cognition(body:UniversalRequest):
    """Single-shot cognitive loop: route → evidence → candidates → arbitration."""
    return await universal(body)

@app.post("/api/universal")
async def universal(body:UniversalRequest):
    q=body.q.strip()
    if not q: raise HTTPException(400,"q required")
    evidence=[]
    if body.web:
        w=await wiki_search(q)
        if w: evidence.append(w)
        if re.search(r"науч|исслед|теор|физик|математ|algorithm|neural|arxiv|квант",q,re.I):
            a=await arxiv_search(q)
            if a: evidence.append(a)
    # The mathematical controller now arbitrates multiple answer candidates.
    # A language model is a replaceable generator, never the authority.
    try:
        from app.core.cognitive_runtime import run as cognitive_run
        result=await cognitive_run(q,evidence,body.history)
    except Exception as exc:
        result={"answer":"AKSI runtime error: "+type(exc).__name__,"route":{"type":"error"},"candidates":[],"selected":"error","confidence":0.0,"contradictions":[]}
    return {
        "ok":True,
        "answer":result["answer"],
        "sources":evidence,
        "controller":"AKSI Cognitive Runtime",
        "mode":"route→evidence→candidates→mathematical arbitration",
        "route":result.get("route",{}),
        "candidates":result.get("candidates",[]),
        "selected":result.get("selected"),
        "confidence":result.get("confidence"),
        "contradictions":result.get("contradictions",[]),
        "epistemic":result.get("epistemic"),
        "plan":result.get("plan",[]),
        "source_domains":result.get("source_domains",[]),
        "evidence_count":result.get("evidence_count",len(evidence))
    }
@app.get("/api/world/search")
async def world_search_get(q:str=Query(...,min_length=1)): return await world_search(WorldSearchRequest(q=q))
@app.post("/echo")
async def echo(request:EchoRequest): return {"echo":request.message,"timestamp":datetime.now(timezone.utc).isoformat(),"length":len(request.message)}
@app.get("/aksi/metrics")
async def metrics(): return {**aksi_metrics,"ai_code_work":{**ai_code_metrics,"languages":dict(ai_code_metrics["languages"]),"operations":dict(ai_code_metrics["operations"]),"total_crypto_keys":len(crypto_keys_storage)},"timestamp":datetime.now(timezone.utc).isoformat()}
@app.get("/aksi/proof")
async def proof():
    from app.core.crypto import get_crypto
    signer = get_crypto()
    signed = signer.get_proof()
    signed_body = {k: v for k, v in signed.items() if k not in ("signature", "alg")}
    canonical = json.dumps(signed_body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    verified = signer.verify_message(canonical, signed["signature"])
    return {
        "proof": signed,
        "verification": {
            "verified": verified,
            "algorithm": "Ed25519",
            "scope": "signature integrity only",
            "verification_profile": "AKSI-Ed25519-Strict-v1",
            "claim_boundary": "A valid signature does not establish factual truth."
        },
        "timestamp": datetime.now(timezone.utc).isoformat()
    }
@app.get("/aksi/seal/public")
async def seal_public():
    try:
        from app.core.crypto import get_crypto; c=get_crypto(); return {"did":c.get_did(),"alg":"Ed25519","publicKeyB64":c.public_key_b64(),"publicKeyPem":c.public_key_pem(),"kid":f"{c.get_did()}#key-1"}
    except Exception as e:return {"ok":False,"error":str(e)}
@app.post("/aksi/seal/verify")
async def seal_verify(body:dict):
    from app.core.crypto import get_crypto
    payload=body.get("payload") or body.get("data") or body; seal=body.get("seal") or (payload.get("seal") if isinstance(payload,dict) else None)
    if not isinstance(payload,dict) or not isinstance(seal,dict): raise HTTPException(400,"payload and seal required")
    verified = get_crypto().verify_seal(payload, seal)
    return {
        "ok": verified,
        "signature_valid": verified,
        "verification_profile": "AKSI-Ed25519-Strict-v1",
        "scope": "signature integrity only",
        "did": get_crypto().get_did(),
    }
@app.post("/aksi/proof/stable")
async def stable(request:ProofStableRequest):
    entry={"signature":request.signature,"timestamp":request.timestamp or datetime.now(timezone.utc).isoformat(),"metrics":request.metrics or aksi_metrics,"stable":True}; proof_storage.append(entry); return {"status":"proof_recorded","entry":entry}
@app.get("/aksi/logs")
async def logs(limit:int=50,level:Optional[str]=None):
    f=logs_storage if not level else [x for x in logs_storage if x.get("level")==level]; return {"logs":f[-limit:],"total":len(f)}
@app.post("/aksi/logs/append")
async def log_append(request:LogAppendRequest):
    e={"level":request.level,"message":request.message,"context":request.context or {},"timestamp":datetime.now(timezone.utc).isoformat()}; logs_storage.append(e); return {"status":"log_appended","entry":e}
@app.get("/aksi/logs/export")
async def log_export(format:str="json"):
    if format=="txt": return PlainTextResponse("\n".join(f"[{x['timestamp']}] [{x['level']}] {x['message']}" for x in logs_storage))
    return {"logs":logs_storage,"exported_at":datetime.now(timezone.utc).isoformat()}
@app.post("/aksi/ai-work/session")
async def aiwork(request:AIWorkSessionRequest):
    if request.action=="start":
        sid=request.session_id or secrets.token_hex(16); ai_work_sessions.append({"session_id":sid,"status":"active","started_at":datetime.now(timezone.utc).isoformat()}); ai_code_metrics["total_sessions"]+=1; return {"status":"session_started","session_id":sid}
    return {"status":"ok"}
@app.get("/aksi/ai-work/sessions")
async def aiwork_sessions(limit:int=50): return {"sessions":ai_work_sessions[-limit:]}
@app.post("/aksi/crypto/record-key")
async def record_key(request:CryptoKeyRecordRequest):
    rec={"key_id":secrets.token_hex(8),"key_hash":hashlib.sha256(request.public_key.encode()).hexdigest(),"key_type":request.key_type,"created_at":datetime.now(timezone.utc).isoformat()}; crypto_keys_storage.append(rec); return {"status":"key_recorded","key_id":rec["key_id"]}
@app.get("/aksi/crypto/keys")
async def keys(limit:int=50): return {"keys":crypto_keys_storage[-limit:]}
if __name__=="__main__":
    import uvicorn; uvicorn.run(app,host="0.0.0.0",port=8000)


# Final route mount: perform after all canonical application routes are declared.
# This is intentionally explicit so the execution-plane routers cannot be omitted
# by import-order/optional-router handling.
for _final_mod in ["app.api.web_gateway","app.api.web_agent","app.api.browser_agent","app.api.core","app.api.discovery","app.api.opportunity","app.api.virtual_cluster","aksi_kernel"]:
    try:
        _final_router = getattr(__import__(_final_mod, fromlist=["router"]), "router")
        _existing = {getattr(_r, "path", None) for _r in app.routes}
        for _route in getattr(_final_router, "routes", []):
            if getattr(_route, "path", None) not in _existing:
                app.router.routes.append(_route)
                _existing.add(getattr(_route, "path", None))
        if _final_mod not in ROUTERS:
            ROUTERS.append(_final_mod)
    except Exception as _exc:
        ROUTER_ERRORS[_final_mod] = {"type": type(_exc).__name__, "error": str(_exc)[:500]}
