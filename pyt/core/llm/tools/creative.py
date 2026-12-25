"""Fresh-context, high-temperature ideation. (kimi-k3.1-pro)

One user message, no history, no tools; the raw ramblings are returned
directly. OUTPUT_TOKENS is a fixed cap on the completion alone: OpenAI's
max_tokens/max_completion_tokens bound generated tokens, not prompt + output
combined, so no prompt-token measurement or shared-budget arithmetic is
needed. max_completion_tokens is used rather than the deprecated max_tokens
because reasoning models reject the latter and it also covers reasoning
tokens. Context-window overflow is the engine's concern, not this tool's.

Model selection follows the sketch/agent.py convention (MODELS, MODEL, model).
"""

from pyt.core import AttrDict
from pyt.core.llm.tools import tool, toolprop, completion

__all__ = ["think_creatively"]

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
    "z-ai/glm-5.3": {
        "api": "https://openrouter.ai/api",
        "key_source": "/home/ponder/ponder/openrouter",
        "provider": {"order": ["z-ai"], "allow_fallbacks": False },
        "has_vision": False,
    },
    "locus": {
        "api": "http://localhost:1312",
        "key_source": None,
        "provider": None,
        "has_vision": True,
    },
}

MODEL = "locus"

model = AttrDict({**MODELS[MODEL], "model": MODEL})

TEMPERATURE = 5.0
OUTPUT_TOKENS = 512
REQUEST_TIMEOUT = 180

def ramble(theme):
    request = {
        "request_timeout": REQUEST_TIMEOUT,
        "temperature": TEMPERATURE,
        "max_completion_tokens": OUTPUT_TOKENS,
        "top_k": 50,
        "top_p": 0.99
    }
    if "provider" in model:
        request["provider"] = model.provider
    response = completion(
        model.api, model.key_source, model.model,
        [{"role": "user", "content": f"Riff loosely on the following theme:\n\n```\n{theme}\n```\n\nYour style should be poetic, aphoristic, free-associating. Your inference temperature has been cranked through the roof; it might be hard to stay coherent, just roll with it. Hold on loosely to the theme."}], **request)
    if "error" in response:
        raise RuntimeError(f"creative completion failed: {response['error']}")
    return response["choices"][0]["message"]["content"]

@tool
class think_creatively:
    """Invoke a specialized text model that will respond in a very loose, free-associating, creative manner. This is *not* a task-worker to instruct rigidly, it is a font of entropy, a mad poet. At a technical level this is ultra-high-temperature inference: the model will try to stay on theme but cannot be expected to follow a rigid template. This tool is for inspiration, not execution. There will be gems in the rambling but you'll have to be the one to pick them out."""

    prompt: str = toolprop(desc="The theme for the creative musings.")

    sync_timeout = REQUEST_TIMEOUT + 10

    def handler(agent, session, args):
        return ramble(args.prompt)
