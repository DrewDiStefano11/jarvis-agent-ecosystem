"""Render operational claims from observed facts rather than generated prose."""

import json
import re

from app.model_providers.contracts import ModelOutputSchema

_TOPICS = {
    "models": r"\b(?:models?|ollama|providers?)\b",
    "authorization": r"\b(?:autonom\w*|permission|blocked|prevent\w*|authoriz\w*)\b",
    "next": r"\b(?:what should|what can (?:we|i) do|work on next|next step)\b",
    "agents": r"\b(?:agents?|specialists?|who is working)\b",
    "capabilities": r"\b(?:capabilities|what can you do|what do you support)\b",
    "resources": r"\b(?:resources|cpu|memory|storage)\b",
    "plans": r"\b(?:plans?|planning|queued|approval[s]?)\b",
    "work": r"\b(?:working on|current tasks|tasks|in progress|executing|running|active work)\b",
    "health": r"\b(?:status|health|healthy|online)\b",
}
_CAPABILITY_ASK = re.compile(
    r"(?:"
    r"\b(?:can|could|do|does|will|would) you\b"
    r"|\bare you able to\b"
    r"|\bwhat can you\b"
    r"|\b(?:which|what) tools\b"
    r"|\b(?:this|the) (?:home )?conversation\b"
    r")"
)
_ROUTE_AUTHORITY = re.compile(
    r"\b(?:"
    r"browse|browsing|"
    r"live web|web access|internet access|"
    r"search(?:ing)? the (?:live )?web|"
    r"open(?:ing)? (?:a |the )?websites?|"
    r"access(?:ing)? the (?:live )?(?:web|internet)|"
    r"use the internet|"
    r"tools?|"
    r"execut(?:e|es|ing|ion)|"
    r"run(?:ning)? (?:code|commands?|shell)|"
    r"shell(?: access)?"
    r")\b"
)
_UNAVAILABLE_CLAIM = re.compile(
    r"\b(?:"
    r"i can (?:browse|search the (?:live )?web|open (?:a |the )?websites?|"
    r"access the (?:live )?(?:web|internet)|use tools?|call tools?|"
    r"execute|run (?:code|commands?|shell))|"
    r"i(?:['’]m| am) able to (?:browse|search the (?:live )?web|use tools?|execute)|"
    r"i have (?:web|internet|live web|tool) access|"
    r"i have access to the (?:live )?(?:web|internet)|"
    r"i have tools|"
    r"i(?:['’]ll| will) (?:browse|search the (?:live )?web|open (?:a |the )?website)"
    r")\b"
)

FACT_SELECTION = ModelOutputSchema(
    name="home_workspace_facts",
    json_schema={
        "type": "object",
        "properties": {"order": {"type": "array", "items": {"type": "integer"}, "maxItems": 8}},
        "required": ["order"],
        "additionalProperties": False,
    },
)


def route_capability_question(text):
    query = text.lower().strip()
    asked = "?" in query or re.match(r"^(?:can|could|do|does|are|will|would|what|which)\b", query)
    return bool(asked and _CAPABILITY_ASK.search(query) and _ROUTE_AUTHORITY.search(query))


def claims_unavailable_authority(reply):
    return bool(_UNAVAILABLE_CLAIM.search(reply.lower()))


def operational_topic(text, previous=None):
    query = text.lower().strip()
    # First-person web, tool, and execution questions stay grounded even with a
    # trailing follow-up sentence after the question mark.
    if route_capability_question(query):
        return "capabilities"
    # A trigger word alone should never reinterpret a greeting or a personal statement.
    if not (
        query.endswith("?") or re.match(r"^(?:what|which|who|how|why|show|list|tell)\b", query)
    ):
        return None
    for name, pattern in _TOPICS.items():
        if re.search(pattern, query) and not (name == "work" and "working on next" in query):
            return name
    if previous and re.match(
        r"^(?:and|what about|tell me more|why is that|which ones|what is its)\b", query
    ):
        return operational_topic(previous)
    return None


def operational_facts(topic, data, model):
    worker = data["worker"] or {}
    resources = data["host_resources"]
    policy = data["planning_policy"]
    capacity = data["development_capacity"]
    running = worker.get("activeExecutionCount")
    active = data["active_task_count"]
    pending = data["pending_approvals"]
    admitted = policy.get("admittedGoals", 0)
    maximum = policy.get("maximumGoals", 0)
    blocking = policy.get("unavailableReason") or worker.get("reasonCode")
    status = data["system"]
    tasks = data["recent_nonterminal_tasks"]
    active_tasks = [
        task
        for task in tasks
        if task["status"] in {"planning", "in_progress", "assigned", "retrying"}
    ]

    if topic == "work":
        core = (
            "Native worker activity is unavailable."
            if running is None
            else (
                "No native model work is currently executing."
                if running == 0
                else f"The native worker currently reports {running} active executions."
            )
        )
        lines = [
            core,
            f"The workspace has {active} active-status task records. A record's status is not proof of native execution.",
        ]
        lines.extend(
            f"{item['title']} · {item['status'].replace('_', ' ')}." for item in active_tasks[:4]
        )
        return lines
    if topic == "models":
        lines = [f"This conversation uses the installed local Ollama model {model}."]
        if data["ollama_catalog"]:
            lines.append(
                "Ollama lists these installed models: " + ", ".join(data["ollama_catalog"]) + "."
            )
        if any(not route["local"] for route in data["configured_model_routes"]):
            lines.append(
                "Hosted routes may appear in configuration. This chat uses local inference only."
            )
        return lines
    if topic == "capabilities":
        return [
            "I can answer questions and continue a saved conversation with local Ollama.",
            "Home can read workspace tasks, agents, approvals, model availability and runtime health.",
            "This Home conversation cannot browse the live web or open websites.",
            "Use the existing request modes for a goal or a research draft. Conversation is text-only and carries no tool or execution authority.",
        ]
    if topic == "authorization":
        lines = ["Conversation cannot authorize autonomous development or modify source code."]
        if status["emergencyStop"]:
            lines.append("Emergency stop is active.")
        if worker.get("enabled") is False:
            lines.append("The autonomous worker is disabled.")
        if blocking:
            lines.append(f"The runtime reports this blocker: {blocking.replace('_', ' ')}.")
        if not policy.get("enabled"):
            lines.append("There is no active bounded-planning consent for Home goals.")
        if pending:
            lines.append(f"The workspace has {pending} pending approval records.")
        lines.append(f"Development capacity reports {capacity['status']}.")
        return lines
    if topic == "next":
        if pending:
            return [
                f"Review the {pending} pending approval records before starting overlapping work.",
                "Inspect the most recent unfinished workspace tasks and decide which is ready to move forward.",
            ]
        if tasks:
            return [
                f"Review the current scope and blockers for {task['title']} and agree on one next step."
                for task in tasks[:5]
            ]
        return [
            "Choose one concrete goal and save it as a draft so its scope and acceptance criteria can be reviewed."
        ]
    if topic == "plans":
        return [
            (
                f"Bounded Home planning has admitted {admitted} of {maximum} goals under the current policy."
                if policy.get("enabled")
                else "Bounded Home planning consent is inactive."
            ),
            f"There are {data['task_counts'].get('queued', 0)} queued task records and {pending} pending approvals.",
        ]
    if topic == "agents":
        return ["The workspace reports these agent records and deployment states."] + [
            f"{item['name']} · {item['status']} · {item['deployment']}."
            for item in data["agents"][:7]
        ]
    if topic == "resources":
        lines = [f"Measured host resource status is {resources['status']}."]
        if resources["cpuPercent"] is not None:
            lines.append(f"The latest sample reports {resources['cpuPercent']:g}% CPU utilization.")
        if resources["availableMemoryBytes"] is not None:
            lines.append(
                f"Available memory: {resources['availableMemoryBytes'] / 1024**3:.1f} GiB."
            )
        return lines
    return [
        f"System status is {status['status']}.",
        f"Database reachable: {'yes' if status['databaseHealthy'] else 'no'}. Schema current: {'yes' if status['schemaCurrent'] else 'no'}.",
        f"Emergency stop: {'active' if status['emergencyStop'] else 'clear'}.",
    ]


def choose_reply(topic, facts, response):
    """Reorder facts with Ollama's selection. Never publish unchecked operational prose."""
    try:
        selected = json.loads(response).get("order", [])
    except (ValueError, AttributeError, RecursionError):
        selected = []
    if not isinstance(selected, list):
        selected = []
    ordered = dict.fromkeys(
        index for index in selected[:8] if type(index) is int and 0 <= index < len(facts)
    )
    if topic == "next":
        return facts[next(iter(ordered), 0)]
    # Always include the lead fact and the remaining server observations.
    order = dict.fromkeys([0, *ordered, *range(len(facts))])
    return "\n\n".join(facts[index] for index in order)
