from pathlib import Path
from pyt.core.llm.chatlog import load_chatlog
from pyt.core.llm.engine import session_depth
from pyt.core.llm.tools.agent import *
from pyt.core.llm.tools.agent import MAX_DELEGATION_DEPTH
from pyt.core.llm.tools.sandbox import *
from pyt.core.llm.tools.collect import collect_source
from pyt.core.llm.tools.vision import describe_image, look_at_image
from pyt.core.llm.tools.mailbox import send_operator_message, wait_for_operator
from pyt.core.llm.tools.vm import vm
from pyt.core.llm.tools.oracle import consult_oracle

_chatlogs = Path(__file__).parent / "chatlog"

def _load_prompt(filename: str) -> str:
    """Loads a .literal system_prompt from the given chatlog file."""
    try:
        data = load_chatlog(_chatlogs / filename)
        return getattr(data, "system_prompt", "")
    except Exception as e:
        print(f"Warning: could not load system prompt from {filename}: {e}")
        return ""


class AgentMode:
    system_prompt = ""

    def get_tools(agent, session, step): ...

    def get_params(agent, session, step):
        return {}


class DefaultMode(AgentMode):
    system_prompt = ""

    def get_tools(agent, session, step):
        return []

    def get_params(agent, session, step):
        return {"temperature": 0.9}


class WorkerMode(AgentMode):
    system_prompt = _load_prompt("worker.cl")

    def get_tools(agent, session, step):
        tools = [
            run_command,
            finish_work,
            collect_source,
            vm,
            launch_worker,
            compact_context,
            send_input,
            interrupt_command,
            wait_for_command,
            kill_command,
            restart_bash_session,
            discard_command,
            send_operator_message,
            wait_for_operator,
            consult_oracle,
            think_creatively,
            refusal,
        ]

        # Past the delegation limit, don't even offer the tool: a worker that
        # cannot see launch_worker cannot pass its whole task down another
        # level. The handler also refuses, as a second line of defence.
        if session_depth(session) >= MAX_DELEGATION_DEPTH:
            tools = [t for t in tools if t is not launch_worker]

        # a vision-capable model looks at images itself; anything else
        # outsources to a vision model
        if agent.get("has_vision"):
            tools.append(look_at_image)
        else:
            tools.append(describe_image)

        return tools

    def get_params(agent, session, step):
        return {"temperature": 0.9}
