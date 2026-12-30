"""The language model on this computer (Ollama). Nothing is sent anywhere else."""
import json
import logging
import os
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

URL = os.environ.get("PATTERN_AI_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("PATTERN_AI_MODEL", "qwen3.5:2b-q4_K_M")
TIMEOUT = httpx.Timeout(180.0, connect=3.0)                   # the first answer includes loading the model
CONTEXT = 4096                                               # more costs memory; an instruction or one page of text fits
KEEP_LOADED = "15m"                                          # loading takes longer than answering
MAX_ANSWER = 400                                             # tokens
log = logging.getLogger("patterns")
T = TypeVar("T", bound=BaseModel)


class Unavailable(Exception):
    """The local AI cannot be reached, is not installed, or gave no usable answer. The text can be shown to the user."""


def _chat(system: str, message: str, schema: dict | None) -> str:
    body = {"model": MODEL, "stream": False, "think": False, "keep_alive": KEEP_LOADED, "messages": [{"role": "system", "content": system}, {"role": "user", "content": message}],
            "options": {"temperature": 0, "num_ctx": CONTEXT, "num_predict": MAX_ANSWER}}
    if schema:
        body["format"] = schema
    try:
        with httpx.Client(timeout=TIMEOUT, trust_env=False) as client:
            response = client.post(f"{URL}/api/chat", json=body)
    except httpx.TimeoutException as error:
        raise Unavailable("The language assistant took too long to answer.") from error
    except httpx.HTTPError as error:
        raise Unavailable("The language assistant (Ollama) is not running on this computer.") from error
    if response.status_code == 404:
        raise Unavailable(f"The language model {MODEL} is not installed.")
    if response.status_code != 200:
        log.warning("Local AI answered with status %s", response.status_code)
        raise Unavailable("The language assistant could not answer.")
    try:
        return response.json()["message"]["content"]
    except (ValueError, KeyError, TypeError) as error:
        raise Unavailable("The language assistant gave an answer that could not be read.") from error


def ask(system: str, message: str) -> str:
    return _chat(system, message, None).strip()


def ask_for(schema: type[T], system: str, message: str) -> T:
    try:
        return schema.model_validate(json.loads(_chat(system, message, schema.model_json_schema())))
    except (json.JSONDecodeError, ValidationError) as error:
        raise Unavailable("The language assistant gave an answer that could not be read.") from error
