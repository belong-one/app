"""Personal agent powered by OpenAI (used by the two-person demo).

Same job, same instructions and the same draft checks as the Claude agent
(agent_llm.py; SPEC §3, §4): the model talks with the person and fills in the listing through
the `update_listing` tool, and every tool call goes through `build_draft` before it touches
the draft. The model's own judgment that a request singles out one particular person (the tool's
singles_out) refuses a save the same way, and the person is told in the same fixed words
(agent_llm.honest). The shared list of details in use reaches it the same way too, as data in a message
of its own (agent_llm.with_list), never in its instructions. Only the API plumbing differs.

Calls the OpenAI Chat Completions API directly with the standard library, so no extra
package is needed. Configuration (environment variables, or a .env file in the project
folder, which the server loads):

  OPENAI_API_KEY      required
  OPENAI_LUNA_MODEL   optional: the LUNA tier's model, defaults to gpt-6-luna (models.py)
  OPENAI_TERRA_MODEL  optional: the TERRA tier's model, defaults to gpt-6.1-terra (models.py)
  OPENAI_MODEL        optional: pins every tool use here (a listing's turn, a kept change, a reword, Your info, the main
                      agent) to one model, with no step up; else they run on the LUNA tier (DEFAULT_MODEL)
  OPENAI_CHAT_MODEL   optional: the model that writes simulated people's chat replies, defaults to the LUNA tier
                      (CHAT_MODEL); the other tier's model is used if it isn't available

Which model each use runs on, at which reasoning effort, and when a turn steps up to the TERRA tier, is models.py's
routing table (fixed rules, and why): tool uses on LUNA at effort "none", the only effort at which LUNA calls tools
over Chat Completions; a step up after TOOL_ERRORS_TO_ESCALATE refused tool rounds in a row, or for a listing message
longer than LONG_TURN_CHARS, only to a model that can call tools over Chat Completions (the default gpt-6.1-terra
needs the Responses API for tools, so by default the step up is recorded as skipped). A model the key doesn't have
falls back once to the other tier's, if that one can do the job. What actually ran is recorded (models_used,
escalations) and shown on the presenter's panel (describe).
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from . import models, usage

from .agent_llm import (INFO_ROUNDS, MAX_TOOL_ROUNDS, SAVE_CHECK, SYSTEM_PROMPT, UPDATE_LISTING_TOOL, AgentUnavailable,
                        saved_result,
                        build_draft, builds_on, honest, not_saved, profile_so_far, quiet_reply, refused_reply,
                        fresh_from, request_key, said_once, singles_out, turn_drafts, turn_start, who_line, with_list)
# A change the person made on their profile themselves reaches this agent as the same turn (agent_llm.EDIT_TURN,
# written by the demo), with `edit` for build_draft: the same text and the same fixed rule as the Claude agent. So does
# what the person typed themselves (`said`), with which build_draft keeps a wish they didn't say as ideally.

API_URL = "https://api.openai.com/v1/chat/completions"
DEFAULT_MODEL = models.TIER_MODELS[models.ROUTES["listing"].tier]  # the LUNA tier (models.py says why)
CHAT_MODEL = models.TIER_MODELS[models.ROUTES["persona"].tier]
ESCALATIONS_KEPT = 100

OPENAI_TOOL = {
    "type": "function",
    "function": {
        "name": UPDATE_LISTING_TOOL["name"],
        "description": UPDATE_LISTING_TOOL["description"],
        "parameters": UPDATE_LISTING_TOOL["input_schema"],
        "strict": True,
    },
}


# OpenAI's own server errors (5xx) are often momentary: a request is sent again after these pauses (seconds) before the
# turn counts as unavailable. Anything else (a rejected key, a missing model, a rate limit, a bad request) is not retried.
RETRY_PAUSES = (0.6, 1.8)


def _http_post(url: str, payload: dict, headers: dict, timeout: float = 90.0) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


class OpenAIAgent:
    """One instance serves every phone; each phone passes in its own conversation."""

    def __init__(self, api_key: str | None = None, model: str | None = None, post=_http_post, sleep=time.sleep):
        self._sleep = sleep
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        if not self.api_key:
            raise AgentUnavailable("OPENAI_API_KEY isn't set")
        settings = dict(os.environ)
        if model:
            settings["OPENAI_MODEL"] = model  # a model given here pins the tool uses, as OPENAI_MODEL does
        self._settings = settings
        self.model = models.model_for("listing", settings)  # where a listing's turn starts
        self.chat_model = models.model_for("persona", settings)
        self.models_used = {}  # model -> calls it answered
        self.escalations = []  # each step up or fallback: {"use", "from", "to", "why"} (to None: skipped, and why)
        self._missing = set()  # models the key doesn't have: their fallback is used from then on
        self._post = post

    def describe(self) -> str:
        """What the agent runs on, for the presenter: the models that actually answered, else where it starts."""
        return f"OpenAI agent ({', '.join(self.models_used) or self.model})"

    def _start(self, use: str) -> str:
        model = models.model_for(use, self._settings)
        fallback = models.fallback_for(use, model, self._settings)
        return fallback if model in self._missing and fallback else model

    def _note(self, use: str, old, new, why: str) -> None:
        self.escalations.append({"use": use, "from": old, "to": new, "why": why})
        del self.escalations[:-ESCALATIONS_KEPT]

    def _step_up(self, use: str, model: str, why: str) -> str:
        """The model a turn goes on with once a step-up rule fires (models.py): the step-up model, or the same one, with
        the step up recorded as skipped, when there is none it may take."""
        target = models.escalation_for(use, self._settings)
        if target is None or target == model:
            if not any(e["use"] == use and e["to"] is None and e["why"] == why for e in self.escalations[-3:]):
                self._note(use, model, None, why)
            return model
        self._note(use, model, target, why)
        return target

    def respond(self, conversation: list, user_text: str, first_name: str, age_band: str, current=None,
                in_use=None, edit=None, said=None, gender="") -> tuple:
        """Append the person's message, run the agent, and return (reply, draft or None).
        `conversation` is this person's message history; it is only ever appended to,
        except that a turn which fails part-way is removed again. `in_use` is the shared list of
        details in use (Warden.details_in_use(...).vocabulary()), given to the model as data.
        `edit`: what the person changed on their profile themselves, when user_text is the app's turn about it
        (agent_llm.EDIT_TURN): every save is held to agent.keep_edit, and a reply without one is fine.
        `said`: what the person typed themselves, as the demo gives it for where each save lands (agent_llm.typed_for):
        a wish is a must only if they said it (agent_llm.build_draft, the same rule as the Claude agent). `gender`: theirs,
        an account fact, known and never asked (agent_llm.who_line), put on a dating draft by build_draft."""
        start = len(conversation)
        conversation.append({"role": "user", "content": user_text})
        use = "edit" if edit else "listing"
        model = self._start(use)
        if use == "listing" and len(user_text or "") > models.LONG_TURN_CHARS:
            model = self._step_up(use, model, "a long message")
        try:
            return self._run(conversation, first_name, age_band, current, in_use, edit, said, gender, use, model,
                             user_text)
        except AgentUnavailable:
            del conversation[start:]
            raise

    def _run(self, conversation: list, first_name: str, age_band: str, current=None, in_use=None, edit=None,
             said=None, gender="", use="listing", model=None, user_text="") -> tuple:
        system = SYSTEM_PROMPT + who_line(first_name, age_band, gender) + profile_so_far(current)
        replies, draft, attempted, saved, checked, singled, refused = [], None, False, [], None, False, set()
        rounds, refused_rounds, model = 0, 0, model or self._start(use)
        fresh, errored, last_refused = 0, False, False  # where the reply starts (agent_llm.fresh_from)
        last_problems = []  # the last refused save's (agent_llm.quiet_reply)
        while rounds < MAX_TOOL_ROUNDS + (checked is not None):  # the save check is one round more
            rounds += 1
            choice = self._call(system, with_list(conversation, in_use), use=use, model=model)["choices"][0]
            message = choice.get("message") or {}
            if choice.get("finish_reason") == "content_filter" or message.get("refusal"):
                conversation.append({"role": "assistant", "content": "I can't help with that one."})
                return honest(refused_reply(draft), attempted, draft is not None, singled, bool(edit),
                              last_refused), draft
            tool_calls = message.get("tool_calls") or []
            entry = {"role": "assistant", "content": message.get("content") or ""}
            if tool_calls:
                entry["tool_calls"] = tool_calls
            conversation.append(entry)
            if (message.get("content") or "").strip() and checked is None:  # after the save check, only its save counts
                replies.append(message["content"].strip())
            if not tool_calls:
                if attempted or checked is not None or edit:  # after a kept change, no save is a fine answer
                    break
                checked = len(conversation)  # asked once more to save (agent_llm.SAVE_CHECK)
                conversation.append({"role": "user", "content": SAVE_CHECK})
                continue
            outcomes = []
            for call in tool_calls:
                fn = call.get("function") or {}
                if fn.get("name") != "update_listing":
                    result = f"ERROR: unknown tool {fn.get('name')}"
                else:
                    attempted = True
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = None
                    if not isinstance(args, dict):
                        outcomes.append(False)
                        result = "ERROR: the arguments weren't valid JSON. Call update_listing again."
                    else:
                        singled = singled or singles_out(args)
                        new_draft, problems, _ = build_draft(args, first_name, age_band,
                                                             builds_on(args, saved, current), in_use, refused,
                                                             {"changes": edit, "saved": current} if edit else None,
                                                             said, turn_start(args, current), gender)
                        if singles_out(args):
                            refused.add(request_key(args))
                        outcomes.append(not problems)
                        if problems:
                            last_problems = problems
                            result = "ERROR: " + not_saved(problems)
                        else:
                            saved.append(new_draft)
                            result = saved_result(new_draft, user_text, edit,
                                                  len(saved) == len(tool_calls) == 1)
                conversation.append({"role": "tool", "tool_call_id": call.get("id"), "content": result})
            # Every call of this round refused (unreadable arguments, or the draft's fixed checks said no): a step up
            # after TOOL_ERRORS_TO_ESCALATE such rounds in a row (models.py).
            model, refused_rounds = self._after_round(use, model, conversation, len(tool_calls), refused_rounds)
            fresh, errored = fresh_from(outcomes, errored, fresh, replies, bool(saved))
            last_refused = not outcomes[-1] if outcomes else last_refused
            draft = turn_drafts(saved)
        if checked is not None and not attempted:
            del conversation[checked:]  # nothing to save: the check leaves no trace
        reply = said_once(replies[fresh:]) or quiet_reply(draft, bool(edit), last_problems)
        return honest(reply, attempted, draft is not None, singled, bool(edit), last_refused), draft

    def _after_round(self, use: str, model: str, conversation: list, calls: int, refused_rounds: int) -> tuple:
        """(the model for the next round, refused rounds in a row) after a round with `calls` tool calls, whose results
        are the last `calls` messages of the conversation."""
        results = [m.get("content") or "" for m in conversation[-calls:]] if calls else []
        if results and all(str(r).startswith("ERROR") for r in results):
            refused_rounds += 1
            if refused_rounds >= models.TOOL_ERRORS_TO_ESCALATE:
                return self._step_up(use, model, "tool calls refused twice in a row"), 0
            return model, refused_rounds
        return model, 0

    def info_respond(self, conversation: list, user_text: str, first_name: str, so_far: str, save) -> str:
        """The person's chat with their agent about their own info, as the Claude agent's (agent_llm.ClaudeAgent
        .info_respond): the same instructions and the same save_info tool, every call read strictly by save(args)."""
        from .your_info import INFO_SYSTEM, SAVE_INFO_TOOL
        tool = {"type": "function", "function": {"name": SAVE_INFO_TOOL["name"],
                                                 "description": SAVE_INFO_TOOL["description"],
                                                 "parameters": SAVE_INFO_TOOL["input_schema"], "strict": True}}
        start = len(conversation)
        conversation.append({"role": "user", "content": user_text})
        system = INFO_SYSTEM + f"\nThe person you work for: first name {first_name}.\n" + so_far
        replies, model, refused_rounds = [], self._start("info"), 0
        try:
            for _ in range(INFO_ROUNDS):
                choice = self._call(system, conversation, tools=[tool], use="info", model=model)["choices"][0]
                message = choice.get("message") or {}
                if choice.get("finish_reason") == "content_filter" or message.get("refusal"):
                    conversation.append({"role": "assistant", "content": "I can't help with that one."})
                    return "I can't help with that one."
                calls = message.get("tool_calls") or []
                entry = {"role": "assistant", "content": message.get("content") or ""}
                if calls:
                    entry["tool_calls"] = calls
                conversation.append(entry)
                if (message.get("content") or "").strip():
                    replies.append(message["content"].strip())
                if not calls:
                    break
                for call in calls:
                    fn = call.get("function") or {}
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = None
                    result = (save(args) if fn.get("name") == SAVE_INFO_TOOL["name"] and isinstance(args, dict)
                              else "ERROR: call save_info with valid arguments.")
                    conversation.append({"role": "tool", "tool_call_id": call.get("id"), "content": result})
                model, refused_rounds = self._after_round("info", model, conversation, len(calls), refused_rounds)
        except AgentUnavailable:
            del conversation[start:]
            raise
        return said_once(replies)

    def main_respond(self, conversation: list, user_text: str, first_name: str, context: str, run) -> str:
        """The person's chat with their main agent, as the Claude agent's (agent_llm.ClaudeAgent.main_respond): the
        same instructions and the same tools, every call run by run(name, args) through the person's own methods, and
        the same endings (main_agent.REFUSAL, main_agent.UNFINISHED)."""
        from .main_agent import MAIN_ROUNDS, MAIN_SYSTEM, REFUSAL, TOOL_NAMES, UNFINISHED, openai_tools
        start = len(conversation)
        conversation.append({"role": "user", "content": user_text})
        system = MAIN_SYSTEM + "\n" + context
        replies, model, refused_rounds = [], self._start("main"), 0
        try:
            for _ in range(MAIN_ROUNDS):
                choice = self._call(system, conversation, tools=openai_tools(), use="main", model=model)["choices"][0]
                message = choice.get("message") or {}
                if choice.get("finish_reason") == "content_filter" or message.get("refusal"):
                    conversation.append({"role": "assistant", "content": REFUSAL})
                    return REFUSAL
                calls = message.get("tool_calls") or []
                entry = {"role": "assistant", "content": message.get("content") or ""}
                if calls:
                    entry["tool_calls"] = calls
                conversation.append(entry)
                if (message.get("content") or "").strip():
                    replies.append(message["content"].strip())
                if not calls:
                    break
                for call in calls:
                    fn = call.get("function") or {}
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = None
                    if fn.get("name") in TOOL_NAMES and isinstance(args, dict):
                        _, result = run(fn["name"], args)
                    else:
                        result = "ERROR: call one of your tools with valid arguments."
                    conversation.append({"role": "tool", "tool_call_id": call.get("id"), "content": result})
                model, refused_rounds = self._after_round("main", model, conversation, len(calls), refused_rounds)
            else:
                return UNFINISHED
        except AgentUnavailable:
            del conversation[start:]
            raise
        return said_once(replies)

    def chat_json(self, system: str, messages: list, schema: dict) -> dict:
        """One plain reply as JSON matching `schema` (used for simulated people's chat replies)."""
        first = self.chat_model
        order = list(dict.fromkeys([first, models.fallback_for("persona", first, self._settings) or first]))
        for model in order:
            try:
                got = self._chat_json(model, system, messages, schema)
            except AgentUnavailable:
                if model == order[-1]:
                    raise
                self._note("persona", model, order[-1], "the model didn't answer")
                continue
            self._used(model)
            return got
        return {}

    def _used(self, model: str) -> None:
        self.models_used[model] = self.models_used.get(model, 0) + 1

    def _chat_json(self, model: str, system: str, messages: list, schema: dict) -> dict:
        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system}] + messages,
            "response_format": {"type": "json_schema", "json_schema": {"name": "reply", "strict": True, "schema": schema}},
        }
        effort = models.effort(model, models.ROUTES["persona"].effort)
        if effort is not None:
            payload["reasoning_effort"] = effort
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        try:
            response = self._post_retrying(payload, headers)
        except (urllib.error.URLError, TimeoutError) as e:
            raise AgentUnavailable("couldn't get a reply from OpenAI") from e
        usage.charge(usage.openai_tokens(response, payload))  # a person's turn only (usage.metering)
        content = ((response.get("choices") or [{}])[0].get("message") or {}).get("content") or "{}"
        try:
            return json.loads(content)
        except ValueError:
            return {}

    def _call(self, system: str, messages: list, tools=None, use: str = "listing", model: str = None) -> dict:
        """One Chat Completions call for a use, on `model` (else where the use starts), at the use's reasoning effort as
        that model takes it (models.effort). A model the key doesn't have falls back once to the other tier's, if that
        one can call tools over Chat Completions (models.fallback_for), and stays there; else AgentUnavailable."""
        model = model or self._start(use)
        try:
            response = self._send(system, messages, tools, use, model)
        except _NoSuchModel:
            fallback = models.fallback_for(use, model, self._settings)
            if not fallback or fallback in self._missing:
                raise AgentUnavailable(f"OpenAI model '{model}' isn't available to this key (set OPENAI_MODEL)") from None
            self._missing.add(model)
            self._note(use, model, fallback, "the model isn't available to this key")
            model = fallback
            try:
                response = self._send(system, messages, tools, use, model)
            except _NoSuchModel:
                raise AgentUnavailable(f"OpenAI model '{model}' isn't available to this key (set OPENAI_MODEL)") from None
        self._used(model)
        return response

    def _post_retrying(self, payload: dict, headers: dict) -> dict:
        """One request to OpenAI, sent again (RETRY_PAUSES) when OpenAI answers with a server error of its own (5xx)."""
        for pause in (*RETRY_PAUSES, None):
            try:
                return self._post(API_URL, payload, headers)
            except urllib.error.HTTPError as e:
                if pause is None or e.code < 500:
                    raise
                self._sleep(pause)

    def _send(self, system: str, messages: list, tools, use: str, model: str) -> dict:
        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system}] + messages,
            "tools": tools or [OPENAI_TOOL],
        }
        effort = models.effort(model, models.ROUTES[use].effort)  # a phone chat: quick, short turns
        if effort is not None:
            payload["reasoning_effort"] = effort
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        try:
            response = self._post_retrying(payload, headers)
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = json.loads(e.read()).get("error", {}).get("message", "")
            except Exception:
                pass
            if e.code == 401:
                raise AgentUnavailable("the OpenAI key was rejected (check OPENAI_API_KEY)") from e
            if e.code == 404:
                raise _NoSuchModel() from e
            if e.code == 429:
                raise AgentUnavailable("OpenAI rate limit or quota reached") from e
            raise AgentUnavailable(f"OpenAI returned an error ({e.code}{': ' + detail[:120] if detail else ''})") from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise AgentUnavailable("couldn't reach OpenAI (network)") from e
        # What it used, onto the person's count for their plan (usage.py): its own usage fields, else an estimate.
        usage.charge(usage.openai_tokens(response, payload))
        return response


class _NoSuchModel(Exception):
    """The key doesn't have the model asked for (HTTP 404)."""
