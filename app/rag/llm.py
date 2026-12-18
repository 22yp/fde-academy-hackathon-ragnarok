"""
llm.py - a small OpenAI-compatible fallback chain.

The LLM only writes the natural-language `answer`. The scored fields
(`value`, `sources`, `refused`) are decided by deterministic code, so the
service stays correct even when every free model is rate-limited or down.

LLM_CHAIN (in app/.env) lists providers tried in order:
  base_url|model|KEY_ENV_NAME , base_url|model|KEY_ENV_NAME , ...
Set LLM_MOCK=1 to run fully offline (answers are templated from the facts).
"""
from __future__ import annotations
import os


def _chain():
    raw = os.environ.get("LLM_CHAIN", "")
    out = []
    for part in raw.split(","):
        if part.count("|") == 2:
            out.append(part.split("|"))
    return out


def available():
    if os.environ.get("LLM_MOCK"):
        return False
    for base, model, key_env in _chain():
        if key_env == "NONE" or os.environ.get(key_env):
            return True
    return False


def chat(prompt, system=None, max_tokens=320, temperature=0.1):
    """Return model text, or None if no provider answers."""
    if os.environ.get("LLM_MOCK"):
        return None
    try:
        from openai import OpenAI
    except Exception:
        return None
    messages = ([{"role": "system", "content": system}] if system else []) + \
               [{"role": "user", "content": prompt}]
    for base, model, key_env in _chain():
        key = os.environ.get(key_env, "") if key_env != "NONE" else "none"
        if key_env != "NONE" and not key:
            continue
        try:
            client = OpenAI(base_url=base, api_key=key or "none", timeout=35)
            out = client.chat.completions.create(
                model=model, messages=messages,
                max_tokens=max_tokens, temperature=temperature)
            txt = out.choices[0].message.content
            if txt and txt.strip():
                return txt.strip()
        except Exception:
            continue
    return None
