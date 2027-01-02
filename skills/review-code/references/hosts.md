# Hosts other than Claude Code

Pick the row by the name of your subagent tool; it holds for the whole run. In it, agent, prompt and effort are the values the script printed.

| Host | Start an agent | Resume it | Ask the user |
|---|---|---|---|
| `codex` | `spawn_agent`: `task_name` = a short unique name, `fork_turns` = `none`, `agent_type` = agent, `message` = prompt, `reasoning_effort` = effort; then `wait_agent`. The reply arrives as an agent message. | `followup_task` | `request_user_input_async` |
| `agy` | `invoke_subagent`: `TypeName` = agent, `Prompt` = prompt. Start the wave, then end your turn: replies arrive as messages. Go on when all are in. | `send_message` | `ask_question` |
| `qwen` or `qwen-builtin` | `agent`: `subagent_type` = agent, `run_in_background` false. | none: start the same agent again with its prompt plus the correction request | `ask_user_question` |
| `pi` | `subagent`, one call per agent: `async` = true (else pi refuses the rest of the wave), `task` = prompt, `output` = `<run>/<lane>[-<shard>][+<part>].reply` or `<run>/batch-<batch>.reply`. pi wakes you when a run ends. | `subagent_resume` with `options: {"output": <the same path>}` | none |

- `Agent`, `SendMessage` and `AskUserQuestion` in this skill mean the tools of your row. No tool that starts a subagent, by any name: add `--serial` in step 5.
- `${CLAUDE_SKILL_DIR}`: in every file of this skill, write the absolute path of the folder that holds SKILL.md in its place.
- Step 5: add `--host <host>` to `plan.py` and send the `${user_config...}` lines as they are. On `agy` and `pi` pass no `--tool`.
- Tool named `agent`: you are `qwen` when it lists `finder`, else `qwen-builtin`. Also `qwen-builtin` when `.qwen/agents/` in the repository or your home has an agent with a lane's name.
- `qwen`: `model` takes only a grade that the user configured (such as `high`); any other value gives `Unknown model grade "..."`.
- `pi`: when `subagent_agents` shows no web tool for `review-code-sota`, add `--no-sota`.
- Pass `model` and `effort` only when they are not null and your tool takes them. In pi, effort is a suffix of the model: `<model>:high`.
- Step 3's spec finder starts before `plan.py` runs: leave out `model` and `effort`. Its agent is `review-code-spec-finder` (agy, pi), `spec-finder` (qwen), `default` (codex) or `general-purpose` (qwen-builtin). Except on `qwen`, put this line before its prompt: `Instructions: ${CLAUDE_SKILL_DIR}/agents/spec-finder.md. Read this file first and follow it.`
- Replies: never use `--agent`. Pass them on stdin; in pi with `< <output file>`. No transcript is read, so the report says `coverage claimed, not verified`.
- No tool to ask with: if a user is present, ask in plain text and end your turn. Posting, fixing and running a test still need the clear yes of their step. With no user, follow the headless rules.
