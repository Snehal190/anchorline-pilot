"""Gemini via the Interactions API, with JSON output, key rotation and cost tracking."""
import json
import time

from . import config
from .util import http, log, load, save, now_et, HttpError

URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
_key_index = 0


def _record_cost(usage, purpose):
    day = now_et().strftime("%Y-%m-%d")
    costs = load("costs.json", {})
    d = costs.setdefault(day, {"gemini_calls": 0, "input_tokens": 0, "output_tokens": 0,
                               "thought_tokens": 0, "gemini_usd": 0.0, "by_purpose": {},
                               "runs": 0, "actions_minutes": 0.0})
    tin = int(usage.get("total_input_tokens", 0))
    tout = int(usage.get("total_output_tokens", 0))
    tthink = int(usage.get("total_thought_tokens", 0))
    usd = tin / 1e6 * config.GEMINI_PRICE_IN + (tout + tthink) / 1e6 * config.GEMINI_PRICE_OUT
    d["gemini_calls"] += 1
    d["input_tokens"] += tin
    d["output_tokens"] += tout
    d["thought_tokens"] += tthink
    d["gemini_usd"] = round(d["gemini_usd"] + usd, 6)
    d["by_purpose"][purpose] = round(d["by_purpose"].get(purpose, 0.0) + usd, 6)
    save("costs.json", costs)


def ask_json(system, prompt, schema, purpose, thinking="low", model=None):
    """Return parsed JSON that follows `schema`. Raises after all keys fail."""
    global _key_index
    if not config.GEMINI_KEYS:
        raise RuntimeError("No GEMINI_API_KEYS configured")
    body = {
        "model": model or config.GEMINI_MODEL,
        "system_instruction": system,
        "input": prompt,
        "response_mime_type": "application/json",
        "response_format": schema,
        "generation_config": {"temperature": 0.2, "thinking_level": thinking},
    }
    errors = []
    for attempt in range(len(config.GEMINI_KEYS) * 2):
        key = config.GEMINI_KEYS[_key_index % len(config.GEMINI_KEYS)]
        try:
            res = http("POST", URL, headers={"x-goog-api-key": key}, body=body, timeout=180, retries=1)
            _record_cost(res.get("usage", {}), purpose)
            text = ""
            for step in res.get("steps", []):
                if step.get("type") == "model_output":
                    text += "".join(c.get("text", "") for c in step.get("content", []) if c.get("type") == "text")
            return json.loads(text)
        except (HttpError, json.JSONDecodeError, OSError) as e:
            errors.append(str(e)[:300])
            log("gemini error, rotating key:", str(e)[:200])
            _key_index += 1
            time.sleep(2)
    raise RuntimeError("Gemini failed: " + " | ".join(errors[-3:]))
