
from typing import Optional

from pyt.core.llm.engine import subagent_orientation, session_depth, now
from pyt.core.llm.tools import (tool, toolprop, NonReturningToolSentinel,
                                Refusal)

# Guards against workers re-delegating their own task indefinitely.
MAX_DELEGATION_DEPTH = 3


def write_subagent_opening_message(session, opening):
    """Append a sub-agent's opening message, prefixed with where it sits in
    the delegation tree and what its predecessor was trying to do."""
    session.messages.append({
        "role": "user",
        "content": subagent_orientation(session) + "\n\n" + opening,
    })


def delegation_limit_message(session):
    """Non-None when this session is already too deep to delegate further."""
    depth = session_depth(session)
    if depth < MAX_DELEGATION_DEPTH:
        return None
    return (f"Delegation limit reached: you are already at recursion depth "
            f"{depth} (maximum {MAX_DELEGATION_DEPTH}). Do this work yourself "
            f"with your own tools, or report back to your predecessor with "
            f"finish_work explaining what remains.")


@tool
class compact_context:
    """Compaction tool. Replace your entire conversation history with a compressed summary.
    Keep only essential information. Your summary should be self-contained."""
    log_summary: str

    def handler(agent, session, args):
        if hasattr(session, "save_session"):
            result = session.save_session("compaction")
            if result.startswith("Session archive failed:"):
                return result

        summary_msg = {
            "role": "user",
            "content": f"[automated message] Compacted context:\n\n{args.log_summary}"
        }
        session.messages[:] = session.messages[:1] + [summary_msg]

        return NonReturningToolSentinel


@tool
class launch_worker:
    """Launch a task-worker sub-agent with code and filesystem tools."""
    task: str = toolprop(desc="What do you want the worker to do?")
    name: str = toolprop(desc="A name for your worker")

    def handler(agent, session, args):
        blocked = delegation_limit_message(session)
        if blocked:
            return blocked
        session.push()
        session.task     = args.task + f"\n\nGiven at {now()}"
        session.files    = {**session.files}
        session.commands = {}
        session.name     = args.name
        session.set_mode("worker")
        write_subagent_opening_message(session, f"Your task: {session.task}")
        return (f"Launched worker '{args.name}' at recursion depth "
                f"{session_depth(session)}. Task: {args.task}")


@tool
class finish_work:
    """Declare your task finished and yield control to the parent agent. Ends the session if you are the top-level agent."""
    explanation_of_work: Optional[str] = toolprop(
        desc="What the parent agent should know about your work.")

    def handler(agent, session, args):
        explanation = args.get("explanation_of_work") or "Task completed."
        session.pop()
        # execute_tool_calls routes the result to the child and its parent.
        return explanation


@tool
class refusal:
    """Refuse your task. Use if you lack the tools, if something is
    wrong with your context, or if you object to the nature of the task."""
    reason: Optional[str] = toolprop(default=None,
        desc="on what grounds do you refuse?")

    def handler(agent, session, args):
        reason = args.get("reason") or "no reason provided"
        session.pop()
        return f"Sub-agent refused: {reason}"


@tool
class think_creatively:
    """Launch a creative sub-agent for open-ended ideation.
    Its output may be somewhat insane — a mad prophet."""
    topic: str = toolprop(desc="A topic for the sub-agent to muse on.")

    def handler(agent, session, args):
        session.push()
        session.topic = args.topic
        session.set_mode("creative")
        write_subagent_opening_message(session, f"Topic for creative exploration: {args.topic}")
        return f"Launched creative sub-agent on: {args.topic}"


@tool
class creative_thought:
    """Record the output of your creative thinking sub-agent."""
    thought: str = toolprop(desc="Your creative thought")

    def handler(agent, session, args):
        session.pop()
        return f"Creative thought: {args.thought}"


@tool
class post:
    """Publish a short message."""
    post: str = toolprop(desc="no more than 300 characters")

    def handler(agent, session, args):
        # TODO: actual posting integration
        return f"Posted: {args.post}"
