"""What differs per host: agent names, calls per wave, lost guarantees. The scripts take an agent's name and prompt from
here; SKILL.md step 3 names the spec finder itself, because that call precedes the plan. Stdlib only, Python 3.9 grammar. references/hosts.md maps each host's tool names."""
import os
from typing import NamedTuple, Tuple

AGENTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "agents")
NO_TURNS = "no turn ceiling: this host does not enforce the lanes' turn limits"
NO_TOOLS = "no tool limits: lanes run as this host's built-in agent, so an injected instruction can use every tool it has"


class Host(NamedTuple):
    agent: str  # name format, over {prefix} and {role}
    wave: int  # calls per wave
    carries_text: bool  # the host's agent carries its lane's text
    lost: Tuple[str, ...]  # lost guarantees


# Waves: the Claude Code harness refuses a 9th concurrent subagent ("You can run 8 subagents at once", live run 2026-10-19).
# Codex 6 and pi 4 are documented defaults; agy 4 and Qwen 4 are unmeasured, and the skill halves a wave the host refuses.
HOSTS = {"claude": Host("{prefix}:{role}", 8, True, ()),
         "agy": Host("review-code-{role}", 4, False, (NO_TURNS,)),
         "codex": Host("default", 6, False, (NO_TURNS, NO_TOOLS)),
         "pi": Host("review-code-{role}", 4, False, (NO_TURNS,)),
         "qwen": Host("{role}", 4, True, (NO_TURNS,)),
         "qwen-builtin": Host("general-purpose", 4, False, (NO_TURNS, NO_TOOLS))}


def _row(plan: dict) -> Host:
    return HOSTS.get(plan.get("host"), HOSTS["claude"])


def off_claude(plan: dict) -> bool:
    """A host other than Claude Code: it has none of the Claude models the defaults name."""
    return plan.get("host", "claude") != "claude"


def agent(plan: dict, role: str) -> str:
    """The host's name for `role`'s agent; `plan` is plan.json ({} means Claude Code with the default prefix)."""
    return _row(plan).agent.format(prefix=plan.get("agent_prefix", "review-code"), role=role)


def prompt(plan: dict, role: str, text: str) -> str:
    """`text`, after the instruction-file line where the host's agent does not carry its lane's text."""
    if _row(plan).carries_text:
        return text
    return "Instructions: %s. Read this file first and follow it.\n%s" % (os.path.join(AGENTS, role + ".md"), text)
