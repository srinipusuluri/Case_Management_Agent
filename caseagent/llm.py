"""Thin Ollama client. Every call is traced (latency, tokens, success)."""
import json
import time
import urllib.error
import urllib.request

from . import config, db


class LLMError(RuntimeError):
    pass


def _post(path, payload, timeout=600):
    req = urllib.request.Request(config.OLLAMA_URL + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return json.load(res)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LLMError(f"Ollama call failed ({exc}). Is `ollama serve` running?") from exc


def chat(messages, *, job, case_id=None, schema=None, tools=None, temperature=0.1):
    payload = {"model": config.MODEL, "messages": messages, "stream": False, "think": False,
               "options": {"temperature": temperature, "num_ctx": 8192}}
    if schema:
        payload["format"] = schema
    if tools:
        payload["tools"] = tools
    start, ok, detail, res = time.time(), 0, "", {}
    try:
        res = _post("/api/chat", payload)
        ok = 1
        return res["message"]
    except LLMError as exc:
        detail = str(exc)
        raise
    finally:
        db.insert("traces", case_id=case_id, job=job, model=config.MODEL,
                  ms=int((time.time() - start) * 1000), prompt_tokens=res.get("prompt_eval_count"),
                  output_tokens=res.get("eval_count"), ok=ok, detail=detail, created_at=time.time())


def chat_json(system, user, schema, *, job, case_id=None):
    """Structured output. One retry, then give up so the caller can hand off to a human."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    for _ in range(2):
        text = chat(messages, job=job, case_id=case_id, schema=schema).get("content", "")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            continue
        if valid(data, schema):
            return data
    raise LLMError(f"Model did not return valid JSON for job '{job}'")


def valid(data, schema):
    """Check the parts of JSON Schema we use, before anything is written to the CRM."""
    kind = schema.get("type")
    if "enum" in schema:
        return data in schema["enum"]
    if kind == "object":
        return (isinstance(data, dict)
                and all(k in data for k in schema.get("required", []))
                and all(valid(v, schema["properties"][k]) for k, v in data.items()
                        if k in schema["properties"]))
    if kind == "array":
        return isinstance(data, list) and all(valid(v, schema["items"]) for v in data)
    if kind == "string":
        return isinstance(data, str)
    if kind == "number":
        return isinstance(data, (int, float)) and not isinstance(data, bool)
    if kind == "boolean":
        return isinstance(data, bool)
    return True


def embed(text, kind="query"):
    prefix = "search_query: " if kind == "query" else "search_document: "
    return _post("/api/embed", {"model": config.EMBED_MODEL, "input": prefix + text})["embeddings"][0]
