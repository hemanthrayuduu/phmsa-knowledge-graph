"""The supervisor: one structured plan for a question, and the check that the plan can run.

A plan is steps for three specialists. Each step names the steps whose notes it needs, so code can run the ones that
don't depend on each other side by side. The supervisor sees the question only, never a tool result. An invalid plan
goes back to it once with the error; a second invalid plan ends the investigation.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

import anthropic
from pydantic import BaseModel, Field, ValidationError

from phmsa_kg.agents.single import MODEL, PURPOSE, AgentFailed, prompt
from phmsa_kg.llm import calls
from phmsa_kg.llm.trace import Trace

MAX_STEPS = 8
VERSION = "supervisor-v2"
EFFORT = "high"
MAX_TOKENS = 4000
Specialist = Literal["graph_analyst", "rules_expert", "compliance_checker"]
SPECIALISTS = ("graph_analyst", "rules_expert", "compliance_checker")
CACHE = {"type": "ephemeral"}


class InvalidPlan(ValueError):
    pass


class Step(BaseModel):
    id: str
    specialist: Specialist
    task: str
    inputs: dict[str, str] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)


class Plan(BaseModel):
    steps: list[Step]


class _Input(BaseModel):
    name: str
    value: str


class _StepDraft(BaseModel):
    """A step as the model writes it. Structured outputs have no free-form object, so `inputs` is a list of pairs."""
    id: str
    specialist: Specialist
    task: str
    inputs: list[_Input]
    depends_on: list[str]


class _PlanDraft(BaseModel):
    steps: list[_StepDraft]

    def plan(self) -> Plan:
        return Plan(steps=[Step(id=s.id, specialist=s.specialist, task=s.task,
                                inputs={pair.name: pair.value for pair in s.inputs}, depends_on=s.depends_on)
                           for s in self.steps])


def validate(plan: Plan) -> None:
    """Raises InvalidPlan: no steps, more than MAX_STEPS, a repeated ID, a dependency that isn't a step, or a cycle."""
    steps = plan.steps
    if not steps:
        raise InvalidPlan("The plan has no steps.")
    if len(steps) > MAX_STEPS:
        raise InvalidPlan(f"The plan has {len(steps)} steps; at most {MAX_STEPS} are allowed.")
    ids = [step.id for step in steps]
    if len(set(ids)) != len(ids):
        raise InvalidPlan("Step IDs must be unique.")
    for step in steps:
        if step.specialist not in SPECIALISTS:
            raise InvalidPlan(f"Step {step.id} names an unknown specialist {step.specialist!r}.")
        for need in step.depends_on:
            if need not in ids:
                raise InvalidPlan(f"Step {step.id} depends on {need!r}, which is not a step.")
    done: set[str] = set()
    while len(done) < len(steps):
        ready = {s.id for s in steps if s.id not in done and set(s.depends_on) <= done}
        if not ready:
            raise InvalidPlan("The plan has a cycle: some steps depend on each other, so none can start first.")
        done |= ready


def waves(plan: Plan) -> list[list[Step]]:
    """The steps in waves: each step runs in the first wave after all the steps it depends on. A valid plan only."""
    done: set[str] = set()
    remaining = list(plan.steps)
    out: list[list[Step]] = []
    while remaining:
        wave = [step for step in remaining if set(step.depends_on) <= done]
        out.append(wave)
        done |= {step.id for step in wave}
        remaining = [step for step in remaining if step.id not in done]
    return out


async def make_plan(question: str, client: Any, trace: Trace, *, as_of: date | None = None,
                    state: str | None = None, system: str | None = None, failed: tuple[str, str] | None = None) -> Plan:
    """One structured-output call at effort high. `failed` is a rejected plan's text and why, for the second ask.
    Raises AgentFailed when the reply is refused, cut off, or not a plan; InvalidPlan is for `validate`."""
    content = f"Question: {question}"
    if state and system:
        content += f"\n\nState: {state}. System: {system}."
    if as_of is not None:
        content += f"\n\nAnswer as of {as_of.isoformat()}."
    if failed is not None:
        content += (f"\n\nYour previous plan was rejected: {failed[1]}\nThe rejected plan:\n{failed[0]}\n"
                    "Return a corrected plan.")
    try:
        response = await calls.acreate(
            client, purpose=PURPOSE, role="supervisor", trace=trace, prompt_version=VERSION, model=MODEL,
            max_tokens=MAX_TOKENS, system=[{"type": "text", "text": prompt(VERSION), "cache_control": CACHE}],
            messages=[{"role": "user", "content": content}],
            output_config={"effort": EFFORT,
                           "format": {"type": "json_schema", "schema": anthropic.transform_schema(_PlanDraft)}})
    except calls.LLMFailure as failure:
        raise AgentFailed(f"The supervisor stopped without a plan: {failure}") from failure
    text = calls.text_of(response)
    try:
        draft = _PlanDraft.model_validate_json(text)
    except ValidationError as invalid:
        raise _Unreadable(text, str(invalid)) from invalid
    for step in draft.steps:
        names = [pair.name for pair in step.inputs]
        repeated = sorted({name for name in names if names.count(name) > 1})
        if repeated:
            raise _Unreadable(text, f"Step {step.id} gives the input {', '.join(repr(n) for n in repeated)} twice; "
                                    "each input name may appear once.")
    return draft.plan()


class _Unreadable(InvalidPlan):
    def __init__(self, text: str, why: str):
        super().__init__(f"The reply is not a plan this system can read: {why}")
        self.text = text


async def plan_for(question: str, client: Any, trace: Trace, as_of: date | None = None, *,
                   state: str | None = None, system: str | None = None) -> Plan:
    """The supervisor's valid plan. An invalid one goes back once with its error; a second ends in AgentFailed."""
    failed: tuple[str, str] | None = None
    for attempt in (1, 2):
        try:
            plan = await make_plan(question, client, trace, as_of=as_of, state=state, system=system, failed=failed)
            validate(plan)
            return plan
        except InvalidPlan as invalid:
            text = invalid.text if isinstance(invalid, _Unreadable) else plan.model_dump_json()
            if attempt == 2:
                raise AgentFailed(f"The supervisor's plan was invalid twice, so no investigation ran: {invalid}"
                                  ) from invalid
            failed = (text, str(invalid))
    raise AssertionError("unreachable")
