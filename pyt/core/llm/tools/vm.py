"""Agent access to an optionally provisioned, project-neutral VM.

Author: kimi-k3.1-pro.
"""

from typing import Literal, Optional

from pyt.core.llm.tools import tool, toolprop
from pyt.lib import vm as _vm


@tool
class vm:
    """Operate an optional virtual machine through operator-provided wrappers.

    Prefer your ordinary shell. A VM is heavyweight and clunkier than direct
    shell access; use it ONLY when the ordinary shell cannot mimic the target
    environment sufficiently accurately (for example, a different OS/kernel,
    init system, or privileged system behaviour). Do not use it merely to run
    routine builds/tests or to bypass ordinary tool restrictions.

    The provider defines the guest OS, source locations, users, and commands.
    `sync` means synchronise the provider's chosen inputs; `test` means run its
    chosen environment-specific tests. Inspect the provider's documentation
    before relying on these actions, and use `ssh` for other guest commands.

    Inside the vm, the root password is "givemeroot" and the `ponder` user has password "ooo".

    Actions:
      status    — check whether the configured VM is ready (cheap; call first)
      launch    — start it if needed and wait for readiness
      sync      — run the provider's source/artefact synchronisation
      test      — run the provider's VM-specific test procedure
      ssh       — run a shell command in the guest (requires `command`)
      provision — apply the provider's provisioning/repair procedure
      reset     — restore the provider's baseline; may destroy guest state
      stop      — stop the VM

    The default wrapper directory is /workspace/vm, configurable with VM_DIR. If no VM
    is provisioned, stay in the ordinary shell unless environment fidelity
    genuinely requires asking the operator for one. Long actions may finish in
    the background; timeout limits wrapper execution, not this agent loop."""

    action: Literal["status", "launch", "sync", "test", "ssh",
                    "provision", "reset", "stop"] = toolprop(
        desc="Which provider-defined VM operation to perform.")
    command: Optional[str] = toolprop(
        default=None,
        desc="Shell command to run in the guest. Only used by action='ssh'.")
    timeout: Optional[float] = toolprop(
        default=None,
        desc="Wrapper execution timeout in seconds. Zero or omitted selects the action default.")

    sync_timeout = 600

    def handler(agent, session, args):
        if not _vm.available():
            return _vm.unavailable_message()

        action = args.get("action")
        timeout = args.get("timeout")
        if timeout is not None and timeout < 0:
            return "`timeout` must be non-negative; zero selects the default."
        if action == "ssh":
            command = args.get("command") or ""
            if not command.strip():
                return "action='ssh' requires a non-empty `command`."
            code, out = _vm.ssh(command, timeout=timeout)
        else:
            fn = getattr(_vm, action)
            code, out = fn(timeout=timeout)

        out = (out or "").strip()
        verdict = "OK" if code == 0 else f"exit {code}"
        if len(out) > 12000:
            half = 6000
            out = (out[:half] + f"\n\n... [{len(out) - 2 * half} bytes elided] ...\n\n"
                   + out[-half:])
        return f"[vm {action}: {verdict}]\n{out or '(no output)'}"
