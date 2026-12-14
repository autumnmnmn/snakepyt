"""Thin Python client for an operator-provided virtual machine.

The VM exposes executable wrappers in ``/workspace/vm`` (or ``VM_DIR``). The library
knows nothing about the guest's operating system, source tree, users, or test
commands: those belong to the VM provider. Its ``sync`` and ``test`` wrappers
define what synchronisation and testing mean for that particular environment.

A VM is deliberately heavier than direct shell access. Use one only when the
ordinary shell cannot reproduce the target environment closely enough—for
example, for a different operating system, kernel, init system, or privileged
system behaviour. It is not a general replacement for ``run_command``.

Author: kimi-k3.1-pro.
"""

import os
import subprocess
from pathlib import Path

VM_DIR = Path(os.environ.get("VM_DIR", "/workspace/vm"))
WRAPPERS = ("ssh", "sync", "test", "reset", "launch", "status", "stop", "provision")
DEFAULT_TIMEOUTS = {
    "status": 20,
    "launch": 180,
    "sync": 300,
    "test": 1800,
    "ssh": 300,
    "provision": 120,
    "reset": 120,
    "stop": 30,
}


def _wrapper(name):
    return VM_DIR / name


def available():
    """Return whether the configured VM has an executable status wrapper."""
    return _wrapper("status").is_file() and os.access(_wrapper("status"), os.X_OK)


def unavailable_message():
    return (f"VM unavailable: no executable status wrapper at {_wrapper('status')}. "
            "Use the ordinary shell instead, or ask the operator to provision "
            "this environment if its target cannot be reproduced there.")


def _run(name, *args, timeout=None, capture=True):
    """Run a provider wrapper and return ``(exit_code, combined_output)``."""
    path = _wrapper(name)
    if not path.is_file():
        return 127, (f"[vm] wrapper not found: {path}. The VM provider does "
                     f"not support {name!r}, or the environment is not provisioned.")
    if not os.access(path, os.X_OK):
        return 126, f"[vm] wrapper is not executable: {path}"
    timeout = timeout or DEFAULT_TIMEOUTS[name]
    try:
        proc = subprocess.run(
            [str(path), *args],
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.STDOUT if capture else None,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, (proc.stdout or "" if capture else "")
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        return 124, out + f"\n[vm] {name} timed out after {timeout}s"
    except OSError as exc:
        return 126, f"[vm] could not execute {path}: {exc}"


def status(timeout=None):
    """Return ``(code, text)``; code 0 means the provider reports the VM ready."""
    if not available():
        return 1, unavailable_message()
    return _run("status", timeout=timeout)


def launch(timeout=None):
    """Start the VM and wait for the provider's readiness check."""
    return _run("launch", timeout=timeout)


def stop(timeout=None):
    """Stop the VM using the provider's shutdown policy."""
    return _run("stop", timeout=timeout)


def provision(timeout=None):
    """Apply the provider's guest provisioning or repair procedure."""
    return _run("provision", timeout=timeout)


def sync(timeout=None):
    """Run the provider's source/artefact synchronisation procedure."""
    return _run("sync", timeout=timeout)


def ssh(command, timeout=None):
    """Run a shell command through the provider's guest command wrapper."""
    return _run("ssh", command, timeout=timeout)


def test(timeout=None):
    """Run the provider's VM-specific test procedure."""
    return _run("test", timeout=timeout)


def reset(timeout=None):
    """Run the provider's reset procedure; assume it may destroy guest state."""
    return _run("reset", timeout=timeout)


def summary():
    """Return readiness information suitable for sketches and monitors."""
    code, text = status()
    return {"available": available(), "ready": code == 0,
            "vm_dir": str(VM_DIR), "detail": text.strip()}
