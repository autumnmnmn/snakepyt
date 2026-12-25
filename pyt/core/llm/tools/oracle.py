"""Oracle tool: a two-stage card reading, returning only the refined reading.

Prompt material lives in the ``oracle.cl`` chatlog, system prompts inlined.
Stage 1 produces a broad, deliberately sprawling rough interpretation of the
spread's core; stage 2 reveals the challenge card and distils that rough draft
into the refined reading presented to the caller. Only stage 2 is returned.

The deck is a plain-text file of ``Card Name - interpretive hint`` lines and is
required: a missing or too-short deck simply raises. Model selection follows
the sketch/agent.py and sketch/local/llm/oracle.py convention (MODELS, MODEL,
model). Substitution uses apply_substitutions(mode="raw") so prose
interpolates verbatim instead of being JSON-encoded.

(kimi-k3.1-pro)
"""

import hashlib
import random
from pathlib import Path

from pyt.core import AttrDict
from pyt.core.llm.chatlog import apply_substitutions, load_chatlog
from pyt.core.llm.tools import tool, toolprop, completion

__all__ = ["consult_oracle", "oracle_reading"]

CHATLOG = Path(__file__).parent.parent / "chatlog" / "oracle.cl"
CARDS_PATH = "/home/ponder/ponder/oracle/cards"

MODELS = {
    "kimi-k3.1-pro": {
        "api": "https://api.neuralwatt.com",
        "key_source": "/home/ponder/ponder/neuralwatt",
        "has_vision": True,
    },
    "glm-5.3": {
        "api": "https://api.neuralwatt.com",
        "key_source": "/home/ponder/ponder/neuralwatt",
        "has_vision": False,
    },
    "glm-5.3-flash": {
        "api": "https://api.neuralwatt.com",
        "key_source": "/home/ponder/ponder/neuralwatt",
        "has_vision": False,
    },
    "locus": {
        "api": "http://localhost:1312",
        "key_source": None,
        "provider": None,
        "has_vision": True,
    },
}

MODEL = "kimi-k3.1-pro"

model = AttrDict({**MODELS[MODEL], "model": MODEL})

REQUEST_TIMEOUT = 180
# Two sequential completions; wait synchronously through both instead of
# detaching and surfacing the reading only on a later step.
SYNC_TIMEOUT = 2 * REQUEST_TIMEOUT + 20


def load_deck(path):
    with open(path) as f:
        return [(line.split(' - ')[0].strip(), line.split(' - ')[-1].strip())
                for line in f if line.strip()]


def draw(deck, query, n=5):
    """Deterministically draw *n* cards seeded by the query's sha256."""
    seed = int(hashlib.sha256(query.encode('utf-8')).hexdigest(), 16)
    return random.Random(seed).sample(deck, n)


def render(entries, subs):
    return apply_substitutions(entries, subs, mode="raw")


def complete(messages):
    request = {"request_timeout": REQUEST_TIMEOUT}
    if "provider" in model:
        request["provider"] = model.provider
    response = completion(model.api, model.key_source, model.model, messages,
                          **request)
    if "error" in response:
        raise RuntimeError(f"oracle api error: {response['error']}")
    return response["choices"][0]["message"]["content"]

def oracle_reading(query):
    lens, *rest = draw(load_deck(CARDS_PATH), query)
    core, (challenge, challenge_desc) = rest[:-1], rest[-1]
    subs = {
        "query": query,
        "lens": lens[0], "lens_desc": lens[1],
        "core_cards": "\n".join(f"[{c}] ({d})" for c, d in core),
        "challenge": challenge, "challenge_desc": challenge_desc,
    }

    prompts = load_chatlog(CHATLOG)
    rough = complete(render(prompts.stage1, subs))
    return complete(render(prompts.stage2, {**subs, "rough": rough}))

@tool
class consult_oracle:
    """Consult an oracle deck for guidance. Provide an intention; this will seed the RNG
    for a draw of five cards. A specialized oracle agent with a deep understanding of the cards
    will provide interpretive guidance relating the draw to your intention, providing a detailed
    symbolic analysis. This happens in one shot, and the more quality you put in to your
    intention the more you'll get out of it."""

    query: str = toolprop(
        desc="Your intention or question going into the reading.")

    sync_timeout = SYNC_TIMEOUT

    def handler(agent, session, args):
        return oracle_reading(args.query)
