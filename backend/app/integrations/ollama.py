"""One local inference slot. A timeout fails closed until process restart."""
import concurrent.futures
import json
import threading
import time
from urllib.parse import urlsplit

import httpx

from app.schemas.ai_diagnosis import Selection
from app.services.ai_context import SYSTEM, canonical

MODEL = "qwen2.5:1.5b-instruct"
EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=1)
SLOT = threading.Lock()
UNAVAILABLE = threading.Event()


class AIUnavailable(Exception):
    pass


class Ollama:
    def __init__(self,url,digest,runtime,deadline=60,transport=None):
        if url not in {"http://127.0.0.1:11434","http://ollama.aegis-system.svc.cluster.local:11434"}:
            raise AIUnavailable("untrusted_endpoint")
        if not digest or not runtime:
            raise AIUnavailable("missing_model_identity")
        self.url,self.digest,self.runtime = url,digest,runtime
        self.deadline = min(60,max(1,float(deadline)))
        self.transport = transport

    def generate(self,data):
        if UNAVAILABLE.is_set():
            raise AIUnavailable("runtime_recovery_required")
        if not SLOT.acquire(blocking=False):
            raise AIUnavailable("busy")
        try:
            future = EXECUTOR.submit(self._generate,data)
        except Exception:
            SLOT.release()
            raise
        # The worker owns the slot until I/O has actually ended, even if its
        # caller times out or disconnects. No unbounded task submission.
        future.add_done_callback(lambda _: SLOT.release())
        try:
            return future.result(timeout=self.deadline)
        except concurrent.futures.TimeoutError:
            UNAVAILABLE.set()
            raise AIUnavailable("timeout") from None

    def _generate(self,data):
        started = time.monotonic()
        payload = dict(model=MODEL,system=SYSTEM,prompt=canonical(data),
            format=Selection.model_json_schema(),stream=False,keep_alive=0,
            options=dict(temperature=0,num_ctx=2048,num_predict=384,num_gpu=0))
        if len(canonical(payload).encode())>8192:
            raise AIUnavailable("request_limit")
        def read(client,path,body=None):
            remaining = self.deadline-(time.monotonic()-started)
            if remaining<=0:
                raise AIUnavailable("timeout")
            with client.stream("POST" if body else "GET",path,json=body,
                               timeout=httpx.Timeout(remaining,connect=min(3,remaining))) as response:
                response.raise_for_status()
                output=bytearray()
                for chunk in response.iter_bytes(chunk_size=8192):
                    if time.monotonic()-started>=self.deadline:
                        raise AIUnavailable("timeout")
                    output.extend(chunk)
                    if len(output)>65536:
                        raise AIUnavailable("response_limit")
                return json.loads(output)
        try:
            with httpx.Client(base_url=self.url,trust_env=False,follow_redirects=False,transport=self.transport) as client:
                if read(client,"/api/version").get("version")!=self.runtime:
                    raise AIUnavailable("wrong_runtime")
                tags=read(client,"/api/tags")
                if not any(m.get("name")==MODEL and m.get("digest")==self.digest for m in tags.get("models",[])):
                    raise AIUnavailable("wrong_model")
                result=read(client,"/api/generate",payload)
                if result.get("done") is not True or result.get("done_reason")!="stop" or result.get("model")!=MODEL:
                    raise AIUnavailable("incomplete_generation")
                return Selection.model_validate_json(result["response"])
        except AIUnavailable as exc:
            if str(exc)=="timeout":
                UNAVAILABLE.set()
            raise
        except httpx.TimeoutException:
            UNAVAILABLE.set()
            raise AIUnavailable("timeout") from None
        except (httpx.HTTPError,ValueError,TypeError,KeyError,AttributeError):
            raise AIUnavailable("invalid_runtime_response") from None
