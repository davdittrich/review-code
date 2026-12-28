"""What differs per host: agent names, calls per wave, lost guarantees. The one owner of an agent's name and prompt. Stdlib only,
Python 3.9 grammar. references/hosts.md maps each host's tool names."""
import os

AGENTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "agents")
NO_TURNS = "no turn ceiling: this host does not enforce the lanes' turn limits"
NO_TOOLS = "no tool limits: lanes run as this host's built-in agent, so an injected instruction can use every tool it has"
# host: (agent name, calls per wave, the agent carries its lane's text, lost guarantees).
# Waves: the Claude Code harness refuses a 9th concurrent subagent ("You can run 8 subagents at once", live run 2026-10-19).
# Codex 6 and pi 4 are documented defaults; agy 4 and Qwen 4 are unmeasured, and the skill halves a wave the host refuses.
HOSTS = {"claude": ("{prefix}:{role}", 8, True, ()),
         "agy": ("review-code-{role}", 4, False, (NO_TURNS,)),
         "codex": ("default", 6, False, (NO_TURNS, NO_TOOLS)),
         "pi": ("review-code-{role}", 4, False, (NO_TURNS,)),
         "qwen": ("{role}", 4, True, (NO_TURNS,)),
         "qwen-builtin": ("general-purpose", 4, False, (NO_TURNS, NO_TOOLS))}


def _row(plan: dict) -> tuple:
    return HOSTS.get(plan.get("host"), HOSTS["claude"])


def agent(plan: dict, role: str) -> str:
    """The host's name for `role`'s agent; `plan` is plan.json ({} means Claude Code with the default prefix)."""
    return _row(plan)[0].format(prefix=plan.get("agent_prefix", "review-code"), role=role)


def prompt(plan: dict, role: str, text: str) -> str:
    """`text`, after the instruction-file line where the host's agent does not carry its lane's text."""
    if _row(plan)[2]:
        return text
    return "Instructions: %s. Read this file first and follow it.\n%s" % (os.path.join(AGENTS, role + ".md"), text)
