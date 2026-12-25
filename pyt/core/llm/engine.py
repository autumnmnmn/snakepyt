"""Generic machinery for tool-calling agent loops.

Sessions, archiving, API calls, tools, and delegation live here; a sketch
supplies configuration, monitors, and main().
"""
import copy
import json
import os
import queue
import random
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from pyt.core import AttrDict, proxy
from pyt.core.llm.tools import tool_call, NonReturningToolSentinel, Refusal


def now():
    fmt = "%d.%m.%Y t%H.%M.%S"
    return f"Timestamp: {datetime.now().strftime(fmt)}\nTime format: {fmt}"


def timestamp_id():
    return datetime.now().strftime("%d.%m.%Y_t%H.%M.%S")


def is_automated(msg):
    content = msg.get("content")
    return isinstance(content, str) and content.startswith("[automated message]")


def model_system_prompt(mode, model):
    """Render a mode's system prompt with this run's exact model identifier."""
    prompt = getattr(mode, "system_prompt", "")
    if not prompt:
        return ""
    identifier = model.get("model", model) if model is not None else None
    return re.sub(r"\$\{\s*model_name\s*\}", str(identifier), prompt)


def root_session(session):
    """Walk .parent to the top-level session (root's parent is itself)."""
    root = session
    while True:
        parent = root.get("parent")
        if parent is None or parent is root:
            break
        root = parent
    return root


def backoff_seconds(streak, base=2.0, cap=300.0):
    delay = min(cap, base * 2 ** max(0, streak - 1))
    return delay * (0.75 + 0.5 * random.random())


def interruptible_sleep(seconds, session):
    deadline = time.time() + seconds
    while True:
        remaining = deadline - time.time()
        if remaining <= 0 or session.get("finished"):
            return
        time.sleep(min(0.5, remaining))


def drain_operator_inbox(session):
    """Deliver waiting operator mail on the root, never raising."""
    try:
        from pyt.core.llm.tools import mailbox
        messages = mailbox.drain_inbox()
        inbox = root_session(session)["messages"]
        for text in messages:
            inbox.append({"role": "user", "content": f"[autumn] {text}"})
        return len(messages)
    except Exception as e:
        print(f"operator inbox drain failed: {e}")
        return 0


class FailedApiCall(Exception):
    def __init__(self, response):
        super().__init__()
        self.response = response


def describe_api_error(response):
    """Show the provider's error, including its structured metadata."""
    err = response.get("error", response)
    if not isinstance(err, dict):
        return str(err)
    parts = [str(err.get("message", err))]
    for key in ("type", "code"):
        if err.get(key) is not None:
            parts.append(f"{key}: {err[key]}")
    if isinstance(err.get("metadata"), dict):
        parts.append(f"metadata: {json.dumps(err['metadata'], default=str)}")
    return "\n".join(parts)


def is_context_error(response):
    """Only the provider's explicit context overflow permits trimming."""
    err = response.get("error", response)
    if not isinstance(err, dict):
        return False
    if err.get("type") == "exceed_context_size_error":
        return True
    message = str(err.get("message", "")).lower()
    return "context" in message and any(
        phrase in message
        for phrase in ("exceed", "too long", "too large", "maximum", "reduce"))


# ── session stack ────────────────────────────────────────────────

# this looks ripe for reification as a class tbh: several fns that all take "session" as first input. signature of an ad-hoc class

def new_session(snapbox_name, task, mode, messages=None):
    return AttrDict({
        "messages": messages if messages is not None else [],
        "async_events": queue.Queue(),
        "temperature": 1.0,
        "topic": "",
        "files": {},
        "commands": {},
        "images": [],
        "image_sources": [],
        "mode": mode,
        "snapbox_name": snapbox_name,
        "task": task,
        "depth": 0,
    })


def session_depth(session):
    """Count real parent links, also for restored sessions."""
    depth, node = 0, session
    while True:
        parent = node.get("parent")
        if parent is None or parent is node:
            return depth
        depth += 1
        node = parent


def session_ancestry(session):
    """This session and its ancestors, outermost first."""
    chain, node = [], session
    while True:
        chain.append(node)
        parent = node.get("parent")
        if parent is None or parent is node:
            break
        node = parent
    return list(reversed(chain))


def subagent_orientation(session):
    """Give a sub-agent its depth and predecessor's task."""
    ancestry = session_ancestry(session)
    depth = len(ancestry) - 1
    position = ("You are the top-level agent (recursion depth 0); autumn "
                "talks to you directly." if not depth else
                f"You are a sub-agent at recursion depth {depth} "
                f"(0 = the top-level agent autumn talks to directly).")
    lines = ["## Where you sit in the delegation tree", position]
    if session.get("name"):
        lines.append(f"Your worker name: {session['name']}.")
    if depth:
        predecessor = ancestry[-2]
        lines += [
            "", "### Your predecessor (the agent that launched you)",
            f"Name: {predecessor.get('name') or predecessor.get('snapbox_name') or 'unnamed'} "
            f"(depth {depth - 1}).",
            "Its task at the moment it delegated to you was:",
            quote_as_context(predecessor.get("task") or "(no task recorded)"), "",
            "Your own task is a piece of that, not the whole of it. Scope your "
            "actions to your instruction; report back rather than re-planning "
            "your predecessor's project. When you finish, control returns to it.",
        ]
    if len(ancestry) > 2:
        lines += ["", "### Full delegation chain (outermost first)"]
        for i, ancestor in enumerate(ancestry):
            first_line = (ancestor.get("task") or "").strip().splitlines()
            summary = first_line[0] if first_line else "(no task)"
            name = ancestor.get("name") or ancestor.get("snapbox_name") or "unnamed"
            lines.append(f"{i}. depth {i} — {name}: {summary}")
    if depth:
        lines += [
            "", "Please do not immediately delegate to further sub-agents: each "
            "level multiplies cost and latency, and deep nesting was a real "
            "failure mode here. If you believe more delegation is genuinely "
            "necessary, say so in your report instead.",
        ]
    return "\n".join(lines)


def quote_as_context(text, prefix="> "):
    return "\n".join(prefix + line for line in str(text).splitlines())


def _push_session(context):
    old = context.session
    new = AttrDict({**old})
    new.parent = old
    new.depth = session_depth(old) + 1
    new.parent_task = old.get("task")
    new.parent_name = old.get("name") or old.get("snapbox_name")
    new.messages = []
    new.async_events = queue.Queue()
    new.images = []
    new.image_sources = []
    context.session = new


def _pop_session(context):
    old = context.session
    context.session = context.session.parent
    if context.session is old:
        context.session.finished = True


def _set_session_mode(context, agent, mode_name):
    mode = agent.modes.get(mode_name) or agent.modes.get("default")
    context.session.mode = mode
    if not context.session.messages:
        sp = model_system_prompt(mode, agent.get("model"))
        if sp:
            context.session.messages.append({"role": "system", "content": sp})


def install_session_plumbing(context, agent):
    """Bind operations to each session and return a live context.session proxy."""
    node = context.session
    while True:
        node.push = lambda: _push_session(context)
        node.pop = lambda: _pop_session(context)
        node.set_mode = lambda name: _set_session_mode(context, agent, name)
        parent = node.get("parent")
        if parent is None or parent is node:
            node.parent = node
            break
        node = parent
    return proxy(lambda: context.session)


def serialize_session_chain(context):
    """Innermost-first plain session dicts, without runtime plumbing."""
    chain = []
    current = context.session
    depth = 0
    while current is not None:
        chain.append({
            "depth": depth,
            "mode": getattr(current.get("mode"), "__name__", None),
            "task": current.get("task"),
            "parent_task": current.get("parent_task"),
            "parent_name": current.get("parent_name"),
            "finished": bool(current.get("finished")),
            "messages": current.get("messages", []),
            "snapbox_name": current.get("snapbox_name"),
            "name": current.get("name"),
        })
        parent = current.get("parent")
        if parent is current:
            break
        current = parent
        depth += 1
    return chain


# ── archiving ────────────────────────────────────────────────────

# Session-history retention by kimi-k3.1-pro. Timestamps, status and counters
# describe an archive, but are not recoverable conversation content.
_ARCHIVE_METADATA = {"updated", "status", "step", "operation"}


def archive_extends(previous, current):
    """Whether *current* retains all conversation data from *previous*.

    Only appends to existing message lists or completed sessions are
    nondestructive. Changing the live session stack or any session metadata
    preserves the old archive even if its messages are a prefix.
    """
    if not isinstance(previous, dict) or not isinstance(current, dict):
        return False
    volatile = _ARCHIVE_METADATA | {"sessions", "completed_sessions"}
    if any(previous.get(key) != current.get(key)
           for key in previous.keys() | current.keys() if key not in volatile):
        return False
    old_sessions = previous.get("sessions", [])
    new_sessions = current.get("sessions", [])
    if len(old_sessions) != len(new_sessions):
        return False
    for old, new in zip(old_sessions, new_sessions):
        if any(old.get(key) != new.get(key)
               for key in old.keys() | new.keys()
               if key != "messages"):
            return False
        messages = old.get("messages", [])
        if len(new.get("messages", [])) < len(messages):
            return False
        if new.get("messages", [])[:len(messages)] != messages:
            return False
    completed = previous.get("completed_sessions", [])
    return (len(current.get("completed_sessions", [])) >= len(completed)
            and current.get("completed_sessions", [])[:len(completed)] == completed)


def make_archiver(directory, model, resumed_from=None):
    """Maintain a resumable latest archive without duplicating growing history.

    A checkpoint replaces the latest history file while it retains everything
    in that file. Destructive edits, compaction and trimming start a new file,
    leaving the last archive that contains the displaced data untouched.
    """
    directory = Path(directory)
    path = directory / "session.json"
    session_id = timestamp_id()
    started = now()
    sequence = 0
    remembered = {}
    previous_payload = None
    history_path = None
    lock = threading.RLock()
    print(f"archiving session to {path}; history in {directory / 'history'}")

    def checkpoint(context, status="running", step=0, operation="checkpoint"):
        nonlocal sequence, previous_payload, history_path
        with lock:
            number = sequence
            sequence += 1
            try:
                chain = serialize_session_chain(context)
                live = session_ancestry(context.session)
                for session, state in zip(live, reversed(chain)):
                    remembered[id(session)] = (session, state)
                live_ids = {id(session) for session in live}
                finished = [{"session": session, "state": state}
                            for sid, (session, state) in remembered.items()
                            if sid not in live_ids]
                payload = {
                    "session_id": session_id, "model": model,
                    "started": started, "updated": now(), "status": status,
                    "step": step, "operation": operation, "sessions": chain,
                    "resumed_from": resumed_from,
                }
                if finished:
                    payload["completed_sessions"] = [e["state"] for e in finished]
                next_history_path = history_path
                if (history_path is None
                        or not history_path.is_file()
                        or not archive_extends(previous_payload, payload)):
                    next_history_path = directory / "history" / (
                        f"{session_id}_{number:06d}_{operation}.json")
                serialized = json.dumps(payload, indent=2, default=str)
                # Commit the selected path only after both writes succeed.
                next_history_path.parent.mkdir(parents=True, exist_ok=True)
                for target in (next_history_path, path):
                    tmp = target.with_name(
                        f"{target.name}.{threading.get_ident()}.tmp")
                    tmp.write_text(serialized)
                    os.replace(tmp, target)
                history_path = next_history_path
                # Serialization returns live message lists; detach our baseline
                # so later in-place edits cannot retroactively change it.
                previous_payload = copy.deepcopy(payload)
            except Exception as e:
                print(f"session archive failed: {e}")
                return f"Session archive failed: {e}"
        return f"Session archived as {history_path.name}."

    def save(context, status="running", step=0, operation="checkpoint"):
        return checkpoint(context, status, step, operation)
    save.before_compaction = lambda context, step: checkpoint(
        context, "archiving", step, "before_compaction")
    save.before_trimming = lambda context, step: checkpoint(
        context, "archiving", step, "before_trimming")
    return save


def load_session_archive(path):
    p = Path(path).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"session archive not found: {path}")
    try:
        data = json.loads(p.read_text())
    except Exception as e:
        raise ValueError(f"could not parse session archive {path}: {e}")
    if not isinstance(data, dict) or not isinstance(data.get("sessions"), list):
        raise ValueError(f"{path} does not look like a session archive "
                         f"(missing a 'sessions' list)")
    if not data["sessions"]:
        raise ValueError(f"session archive {path} contains no sessions")
    return data


def _mode_class(agent, name):
    if not name:
        return agent.modes.get("default")
    key = name.lower()
    if key.endswith("mode"):
        key = key[:-4]
    return agent.modes.get(key) or agent.modes.get("default")


def restore_chain(context, agent, archive, snapbox_name):
    """Restore only the live stack; runtime files/commands stay fresh."""
    chain = list(reversed(archive["sessions"]))
    root = chain[0]
    context.session = new_session(
        snapbox_name=root.get("snapbox_name") or snapbox_name,
        task=root.get("task"), mode=_mode_class(agent, root.get("mode")),
        messages=list(root.get("messages") or []),
    )
    for s in chain[1:]:
        old = context.session
        new = AttrDict({**old})
        new.parent = old
        new.messages = list(s.get("messages") or [])
        new.async_events = queue.Queue()
        new.files = {}
        new.commands = {}
        new.images = []
        new.image_sources = []
        new.mode = _mode_class(agent, s.get("mode"))
        new.task = s.get("task")
        new.depth = s.get("depth", 0)
        new.parent_task = s.get("parent_task")
        new.parent_name = s.get("parent_name")
        if s.get("snapbox_name"):
            new.snapbox_name = s["snapbox_name"]
        if s.get("name") is not None:
            new.name = s["name"]
        context.session = new


# ── context-overrun trimming ─────────────────────────────────────

def valid_message_prefix(msgs):
    """Every assistant tool-call group needs all its tool responses."""
    i, n = 0, len(msgs)
    while i < n:
        msg = msgs[i]
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            k = len(msg["tool_calls"])
            if i + k >= n:
                return False
            for j in range(1, k + 1):
                if msgs[i + j].get("role") != "tool":
                    return False
            i += k + 1
        else:
            i += 1
    return True


def trim_tail(msgs):
    """Remove the tail, including any incomplete tool round."""
    removed = 0
    while len(msgs) > 1:
        msgs.pop()
        removed += 1
        if valid_message_prefix(msgs):
            break
    while len(msgs) > 1 and not valid_message_prefix(msgs):
        msgs.pop()
        removed += 1
    return removed


# ── tool execution ───────────────────────────────────────────────

def run_with_timeout(handler, agent, session, args, timeout=10, label=""):
    """Run a tool, detaching a daemon thread if it exceeds its timeout."""
    result_box = [None]
    exception_box = [None]
    done_event = threading.Event()

    def _target():
        try:
            result_box[0] = handler(agent, session, args)
        except Exception as e:
            exception_box[0] = e
        finally:
            done_event.set()

    threading.Thread(target=_target, daemon=True).start()
    done_event.wait(timeout=timeout)
    if not done_event.is_set():
        tag = f"[{label}] " if label else ""
        def _finish():
            done_event.wait()
            if exception_box[0]:
                msg = f"Error in background task: {exception_box[0]}"
            else:
                msg = result_box[0]
            if msg is not NonReturningToolSentinel:
                session.async_events.put(tag + (str(msg) if msg else "OK"))
        threading.Thread(target=_finish, daemon=True).start()
        if label:
            return (f"Launched long-running task ({label}). Results will be "
                    f"shown when available.")
        return "Launched long-running task. Results will be shown when available."
    if exception_box[0]:
        raise exception_box[0]
    result = result_box[0]
    if result is None or result is NonReturningToolSentinel:
        return result
    return result or "OK"


def execute_tool_calls(agent, session, context, message, tools):
    """Dispatch calls, retaining tool ordering across push/pop."""
    handlers = {t.tool["function"]["name"]: t.handler
                for t in tools if hasattr(t, "handler") and hasattr(t, "tool")}
    timeouts = {t.tool["function"]["name"]: getattr(t, "sync_timeout", 10)
                for t in tools if hasattr(t, "tool")}
    originating_session = context.session
    for call in message["tool_calls"]:
        fn = call["function"]
        call_id = call.get("id", "")
        tool_name = fn["name"]
        def respond(content):
            originating_session.messages.append({
                "role": "tool", "tool_call_id": call_id, "content": content})
        try:
            args = AttrDict(json.loads(fn["arguments"]))
        except Exception as e:
            respond(f"Error: Failed to parse JSON arguments for {tool_name}: "
                    f"{e}\nRaw arguments: {fn['arguments']}")
            continue
        print(f"\nnext action: {tool_name}")
        print(args)
        handler = handlers.get(tool_name)
        if handler is None:
            respond(f"No handler for tool: {tool_name}")
            continue
        try:
            result = run_with_timeout(handler, agent, session, args,
                                      timeout=timeouts.get(tool_name, 10),
                                      label=tool_name)
        except Exception as e:
            result = f"Error executing {tool_name}: {e}\nArgs received: {args}"
        if result is not NonReturningToolSentinel:
            respond(str(result) if result else "OK")
        if (context.session is not originating_session
                and originating_session.parent is context.session):
            context.session.messages.append({
                "role": "user",
                "content": f"[automated message] Sub-agent finished. Report: {result}"})
    pending = originating_session.get("pending_images")
    if pending:
        originating_session.messages.extend(pending)
        pending.clear()


def agent_step(agent, session, context, model):
    """Drain events at a safe point, call the API, and dispatch tools."""
    if hasattr(context, "save_session"):
        bind_session_archiver(session, context.save_session, context)
    while not session.async_events.empty():
        try:
            event = session.async_events.get_nowait()
        except queue.Empty:
            break
        session.messages.append({
            "role": "user",
            "content": f"[automated message] Background task finished: {event}"})
    drain_operator_inbox(session)
    params = AttrDict(model.get("params") or {})
    tools = session.mode.get_tools(agent, session, params)
    if hasattr(session.mode, "get_params"):
        params.update(session.mode.get_params(agent, session, params) or {})
    if hasattr(session.mode, "prepare"):
        session.mode.prepare(agent, session, params)
    extra = {"provider": model.provider} if model.get("provider") else {}
    response = tool_call(
        model.api, model.key_source, model.model, session.messages,
        [t.tool for t in tools], **params, **extra)
    if "error" in response:
        raise FailedApiCall(response)
    choices = response.get("choices", [])
    if choices and "error" in choices[0]:
        raise FailedApiCall(choices[0])
    if not choices:
        raise FailedApiCall({"error": {"message": f"API returned no choices: "
                                                  f"{json.dumps(response, default=str)[:2000]}"}})
    message = choices[0]["message"]
    if not message.get("tool_calls") and not message.get("content"):
        return
    session.messages.append(dict(message))
    if message.get("tool_calls"):
        execute_tool_calls(agent, session, context, message, tools)
    return message


# ── run loop ─────────────────────────────────────────────────────

def operator_wait_episode(context, save, step_i):
    """Wait for operator input, periodically archiving without API calls."""
    try:
        root = root_session(context.session)
        if not root.get("waiting_for_operator"):
            return
        print("hibernating until autumn replies (wait_for_operator active)")
        last_save = 0.0
        while root.get("waiting_for_operator") and not root.get("finished"):
            if drain_operator_inbox(root):
                root.waiting_for_operator = False
                root.operator_wait_deadline = None
                break
            deadline = root.get("operator_wait_deadline")
            if deadline is not None and time.time() >= deadline:
                root.waiting_for_operator = False
                root.operator_wait_deadline = None
                root.messages.append({
                    "role": "user",
                    "content": "[automated message] wait_for_operator timed out — autumn hasn't "
                               "replied; continue without an answer if possible"})
                break
            if time.time() - last_save >= 30:
                save(context, "running", step_i)
                last_save = time.time()
            interruptible_sleep(1.0, root)
    except Exception as e:
        print(f"operator wait episode failed: {e}")


def bind_session_archiver(session, save, context):
    """Expose before-loss archiving to tools on every live session."""
    def archive(operation="manual"):
        name = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(operation))[:80] or "manual"
        step = context.get("step", 0)
        return save(context, "archiving_" + name, step, "before_" + name)
    for node in session_ancestry(context.session):
        node.save_session = archive
    return archive


def run_agent(context, agent, session, model, save, n_steps,
              on_step=None, on_api_message=None):
    """Run up to n_steps; archive after each step and before context loss."""
    context.save_session = save
    context.step = 0
    bind_session_archiver(session, save, context)
    consecutive_failures = 0
    status = "finished"
    step_i = 0
    try:
        for i in range(n_steps):
            step_i = i
            context.step = i
            operator_wait_episode(context, save, i)
            if on_step:
                on_step(session, i)
            try:
                message = agent_step(agent, session, context, model)
                consecutive_failures = 0
                if message is not None and on_api_message:
                    on_api_message(message)
            except FailedApiCall as e:
                consecutive_failures += 1
                detail = describe_api_error(e.response)
                delay = backoff_seconds(consecutive_failures)
                print(f"failed api call #{consecutive_failures} "
                      f"(retry in {delay:.0f}s):\n{detail}")
                if is_context_error(e.response):
                    if hasattr(save, "before_trimming"):
                        result = save.before_trimming(context, step_i)
                        if result.startswith("Session archive failed:"):
                            session.messages.append({"role": "user", "content":
                                "[automated message] " + result +
                                " No messages were trimmed; fix archiving before retrying."})
                            interruptible_sleep(delay, session)
                            save(context, "running", i)
                            continue
                    while session.messages and is_automated(session.messages[-1]):
                        session.messages.pop()
                    removed = trim_tail(session.messages)
                    if not removed and consecutive_failures >= 3:
                        print("context error with nothing left to trim; giving up")
                        status = "context_overflow"
                        break
                    session.messages.append({
                        "role": "user",
                        "content": (
                            "[automated message] The API rejected the last request: "
                            f"{detail}\nThe harness trimmed {removed} message(s) off the "
                            "end of your history to make room (the original task and "
                            "earlier conversation remain in the live context). Use "
                            "compact_context to compress your history into a self-contained "
                            "summary. Immutable pre-compaction and pre-trimming snapshots "
                            "are saved in the run's history directory.")})
                else:
                    session.messages.append({
                        "role": "user",
                        "content": (
                            f"[automated message] API Error (attempt "
                            f"{consecutive_failures}; retrying automatically in "
                            f"{delay:.0f}s, no action needed):\n{detail}")})
                interruptible_sleep(delay, session)
            except Refusal as e:
                consecutive_failures += 1
                print(f"agent refused: {e.reason}")
                session.messages.append({
                    "role": "assistant", "content": f"[refusal] {e.reason}"})
            save(context, "running", i)
            if session.get("finished"):
                break
    except Exception:
        status = "crashed"
        raise
    finally:
        save(context, status, step_i)
