
import subprocess

from pyt.core.llm.tools import tool, toolprop


@tool
class collect_source:
    """Gather every text file from a subtree of the project into a single document.

    Each file's relative path and full contents are presented together as one
    continuous document, injecting a snapshot of the codebase directly into your
    context."""

    path: str = toolprop(
        desc="The subdirectory to collect"
    )

    def handler(agent, session, args):

        cmd = [
            "snapbox-rs", "in-env", "--as", agent.name, "--no-pty", "--",
            "snapbox-rs", "collect", "--local", "-f",
        ]

        if args.path:
            cmd.append(args.path)

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=300
            )
        except subprocess.TimeoutExpired:
            return "[collect timed out after 300 seconds]"

        if result.returncode != 0:
            error = result.stderr.strip() if result.stderr else "unknown error"
            return f"[collect failed: {error}]"

        return result.stdout
