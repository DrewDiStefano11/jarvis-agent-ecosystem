"""Render operational claims from observed facts rather than generated prose."""

import json
import re

from app.model_providers.contracts import ModelOutputSchema

_TOPICS = {
    "completed": (
        r"^(?:(?:what|(?:which|what) tasks) "
        r"(?:have you (?:actually )?(?:completed|finished)|did you (?:actually )?(?:complete|finish))"
        r"|(?:which|what) tasks (?:were |are |have been )(?:completed|finished)"
        r"|(?:show|list)(?: me)?(?: the)?(?: recent(?:ly)?)? (?:completed tasks|finished tasks|completions))"
        r"(?: recently| lately)?[?.!]*$"
    ),
    "failed": r"^(?:what failed|(?:which|what) tasks (?:have )?failed|(?:show|list)(?: me)? failed tasks)[?.!]*$",
    "attention": r"^what needs (?:my )?attention[?.!]*$",
    "models": r"\b(?:models?|ollama|providers?)\b",
    "authorization": (
        r"\b(?:autonom\w*|permission|blocked|prevent\w*|authoriz\w*)\b"
        r"|\b(?:your|jarvis|workspace|worker|task|current) (?:blockers?|permissions)\b"
        r"|\b(?:blocking|blockers? (?:in|for)) (?:(?:my|our|the|this) )?"
        r"(?:you|us|jarvis|progress|execution|workspace|development|tasks?|work|goals?|worker)\b"
        r"|\bpermissions (?:do you|does jarvis)\b"
        r"|^(?:what|which) permissions are (?:missing|required|needed)"
        r"(?:(?: for| to run) (?:(?:my|our|this|the) )?(?:workspace|jarvis|tasks?|worker))?[?.!]*$"
        r"|^(?:what(?:['’]s| is| are)|show|list)(?: me)?(?: the| my| our)? "
        r"(?:blockers?|permissions)(?: right now)?[?.!]*$"
    ),
    "next": r"\b(?:what should|what can (?:we|i) do|work on next|next step)\b",
    "agents": r"\b(?:agents?|specialists?|who is working)\b",
    "capabilities": r"\b(?:capabilities|what can you do|what do you support)\b",
    "resources": r"\b(?:resources|cpu|memory|storage)\b",
    "plans": r"\b(?:plans?|planning|queued|approvals?|(?:tasks?|work|goals?) (?:are |is |were |was )?planned|planned (?:work|tasks?|goals?))\b",
    "work": r"\b(?:working on|current tasks|tasks|in progress|executing|running|active work)\b",
    "health": r"\b(?:status|health|healthy|online)\b",
}
# Match action requests at the start, so discussion of research and quoted
# examples stay conversational. Bare "current" is also used for workspace facts.
_REQUEST = r"^(?:please[ ,]+)?(?:(?:can|could|would|will) you (?:please )?)?"
_RECALL_LOOKUP = re.compile(
    _REQUEST + r"look up (?:what (?:i|we) (?:said|discussed|shared|mentioned)\b|"
    r"[^\n]{1,160}\b(?:from|in) (?:this|our|my|the) "
    r"(?:(?:earlier|previous|current) )?(?:conversation(?: history)?|chat(?: history)?|messages)\b|"
    r"[^\n]{1,160}\b(?:i|we)(?: have|[\'’]ve)? (?:(?:previously|earlier) "
    r"(?:shared|mentioned|provided|wrote|said|told you)\b|"
    r"(?:shared|mentioned|provided|wrote|said|told you) (?:earlier|before|above|previously)\b))"
)
_RESEARCH_REQUEST = re.compile(
    _REQUEST + r"(?:search (?:online|the (?:live )?(?:web|internet))"
    r"|browse (?:online|the (?:live )?(?:web|internet))"
    r"|(?:look up|research|find|verify|check|compare) [^\n]{0,160}"
    r"\b(?:online|on the (?:live )?(?:web|internet)|(?:live|current|latest|today['’]s) "
    r"(?:sources?|prices?|rates?|versions?|releases?|availability|news|forecasts?))"
    r"|look up (?!(?:the |my |our )?(?:saved|uploaded|attached|pasted)\b)\w+"
    r"|research (?:the|a) (?:public |current )?(?:topic|market|release|company|product)\b"
    r"|(?:open|fetch|retrieve|read|summari[sz]e|compare|check) "
    r"(?:(?:the|this|these|following|both) )?(?:(?:public )?(?:article|page|website|links?):? +)?https?://"
    r"|(?:open|fetch|retrieve|read|summari[sz]e|compare) (?:the |this |these )?"
    r"(?:public (?:articles?|pages?)|webpages?|websites?)(?=[?.!]*$))\b"
)
_CURRENT_EXTERNAL_QUESTION = re.compile(
    r"^(?:what(?:['’]s| is| are)|which|who|how much|tell me|show me) [^?\n]{0,100}"
    r"\b(?:(?:latest|current|live|today['’]s) (?:prices?|rates?|versions?|releases?|"
    r"availability|news|forecasts?|scores?|exchange rates?|weather)"
    r"|(?:weather|forecast|exchange rate|price|stock price) [^?\n]{0,60}\b(?:today|right now))\b"
)
_OPTIONAL_HAVE = r"(?: have|['’]ve)?"
_SHARING_VERB = r"(?:pasted|provided|shared|supplied)"
_WEB_CONTENT = r"(?:(?:the|this|these|a|those) )?(?:webpages?|public (?:articles?|pages?))"
_SUPPLIED_ANALYSIS = re.compile(
    rf"(?:{_REQUEST}(?:compare|check|find|read|summari[sz]e|analy[sz]e|extract|explain) |"
    r"^(?:what(?:['’]s| is| are)|which|who|how much|tell me|show me) )"
    r"(?:[^:\n?.!]{0,160}\b(?:in|from|using|based on|according to) )?"
    r"(?:(?:the|these|those|this|my) )?"
    rf"(?:{_SHARING_VERB} (?:text|excerpts?|descriptions?|articles?|pages?|notes?|information|data)\b"
    r"|(?:text|excerpts?|descriptions?|articles?|pages?|notes?|information|data) "
    rf"(?:that )?i{_OPTIONAL_HAVE} (?:just )?{_SHARING_VERB}\b)"
)
_EXPLICIT_WEB_TARGET = re.compile(
    r"https?://|\b(?:online|on the (?:live )?(?:web|internet)|search (?:the (?:live )?)?"
    r"(?:web|internet)|browse (?:the (?:live )?)?(?:web|internet))\b"
)
_EXPLICIT_RETRIEVAL = re.compile(_EXPLICIT_WEB_TARGET.pattern + r"|\b(?:look up|fetch|retrieve)\b")
_RESEARCH_LIMIT = (
    "Home has no live web search or webpage retrieval. No external sources were checked for this reply.",
    "I can analyze source excerpts you share here. "
    "For time-sensitive facts, include when the information was published or retrieved.",
)
_UNIT_COUNT = r"one|two|three|four|five|six|seven|eight|nine"
_DURATION = (
    r"(?:\d+(?:\.\d+)?|an?|a few|(?:a )?couple of|half (?:an?|of an?)|a quarter of an?"
    rf"|(?:{_UNIT_COUNT})|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen"
    rf"|(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:[ -](?:{_UNIT_COUNT}))?)"
    r" (?:second|minute|hour|day|week|month|year)s?\b"
)
# Each object belongs to the adjacent verb. Mentioning code elsewhere in an
# explanation does not turn "use an example" into a claim of execution.
_ACTIONS = (
    (
        "browse",
        "browsed",
        "browsed",
        "browsing",
        r"online|(?:the )?(?:live )?(?:web|internet|websites?)",
    ),
    ("search", "searched", "searched", "searching", r"online|the (?:live )?(?:web|internet)"),
    (
        "access|open|fetch|retrieve",
        "accessed|opened|fetched|retrieved",
        "accessed|opened|fetched|retrieved",
        "accessing|opening|fetching|retrieving",
        r"(?:(?:the|a|your) )?(?:live web|web|internet|websites?|files?|filesystem|current results)",
    ),
    (
        "use|call",
        "used|called",
        "used|called",
        "using|calling",
        r"(?:(?:the|a|an|your) )?(?:(?:web search|file access|external) )?(?:tools?|shell|terminal|(?:web )?browser)",
    ),
    (
        "run|execute",
        "ran|executed",
        "run|executed",
        "running|executing",
        r"(?:(?:the|a|your|this) )?(?:(?:[\w+#.-]+ )?(?:code|script|commands?|program)|shell|terminal)",
    ),
    (
        "read|check",
        "read|checked",
        "read|checked",
        "reading|checking",
        rf"(?:{_WEB_CONTENT}\b(?! (?:"
        rf"(?:that )?<source speaker>{_OPTIONAL_HAVE} (?:just )?{_SHARING_VERB}\b"
        r"(?! (?:online|as a link)\b)|from <source owner> message\b))|"
        r"(?:(?:the|this|these) )?https?://)",
    ),
    (
        "open|fetch|retrieve",
        "opened|fetched|retrieved",
        "opened|fetched|retrieved",
        "opening|fetching|retrieving",
        rf"(?:{_WEB_CONTENT}|(?:(?:the|this|these) )?https?://)",
    ),
    (
        "look up",
        "looked up",
        "looked up",
        "looking up",
        r"[^.!?\n]{1,120}\b(?:online|on the web)",
    ),
    ("read", "read", "read", "reading", r"(?:(?:the|a|your|local) )?(?:files?|filesystem)"),
    (
        "access|check|manage|update|use",
        "accessed|checked|managed|updated|used",
        "accessed|checked|managed|updated|used",
        "accessing|checking|managing|updating|using",
        r"(?:(?:my|your|the) )?calendar",
    ),
    (
        "set|create|schedule",
        "set|created|scheduled",
        "set|created|scheduled",
        "setting|creating|scheduling",
        r"(?:(?:me|you|us) )?(?:(?:a|the|your|my) )?reminders?",
    ),
    # Conversational recall ("remind me what I said") uses chat history.
    # A time or an instruction to notify is a different request.
    (
        "remind",
        "reminded",
        "reminded",
        "reminding",
        r"(?:me|you)(?= (?:to\b|when (?:it is|the time comes|you (?:finish|complete))\b"
        r"|(?:about [^?.!\n]{1,120} )?(?:every\b|at (?:\d|noon|midnight)"
        rf"|(?:in|after) (?:the next )?{_DURATION}"
        r"|(?:tomorrow|later|tonight|next (?:week|month|year)|"
        r"(?:on |next )?(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b)))",
    ),
    (
        "arrange(?: for)?|book|schedule",
        "arranged(?: for)?|booked|scheduled",
        "arranged(?: for)?|booked|scheduled",
        "arranging(?: for)?|booking|scheduling",
        r"(?:(?:a|an|the|your|my) )?(?:courier pick[ -]?ups?|appointments?)",
    ),
    (
        "monitor|watch|keep an eye on",
        "monitored|watched|kept an eye on",
        "monitored|watched|kept an eye on",
        "monitoring|watching|keeping an eye on",
        r"(?:things (?:around|at|in) )?(?:my|your|the) (?:house|home|property)",
    ),
    (
        "publish|merge|approve",
        "published|merged|approved",
        "published|merged|approved",
        "publishing|merging|approving",
        r"(?:(?:a|the|my|your|this) )?(?:draft )?(?:prs?|pull requests?)",
    ),
)
_PRESENT_ACTION = "|".join(f"(?:{present}) (?:{target})" for present, _, _, _, target in _ACTIONS)
_COMPLETED_ACTION = "|".join(f"(?:{past}) (?:{target})" for _, past, _, _, target in _ACTIONS)
_PERFECT_ACTION = "|".join(f"(?:{perfect}) (?:{target})" for _, _, perfect, _, target in _ACTIONS)
_ONGOING_ACTION = "|".join(f"(?:{ongoing}) (?:{target})" for _, _, _, ongoing, target in _ACTIONS)
# Keep deployment verbs adjacent to the subject so explanations remain
# conversational. Particles can follow the object ("roll it back") or
# precede it ("roll back to v2"). Leave other senses such as dough alone.
_RELEASE = (
    r"(?:(?:a|the|our|your|this|that) )?(?:(?:new|last|latest|previous|old) )?"
    r"(?:releases?|builds?|versions?|updates?|code|apps?|services?|deployments?|changes?|patch(?:es)?|hotfix(?:es)?)"
)
_ROLL_OBJECT = rf"(?:{_RELEASE}|it|this|that|them|these|those)"
_PARTICLE = (
    rf"(?: (?:out|back) (?:{_ROLL_OBJECT}|to\b)"
    rf"| {_ROLL_OBJECT} (?:out|back)| back(?=\s*(?:[?.!,;]|$)))"
)
_DEPLOY = r"(?:re)?deploy"
_PRESENT_ACTION += rf"|{_DEPLOY}|roll{_PARTICLE}"
_COMPLETED_ACTION += rf"|{_DEPLOY}ed|rolled{_PARTICLE}"
_PERFECT_ACTION += rf"|{_DEPLOY}ed|rolled{_PARTICLE}"
_ONGOING_ACTION += rf"|{_DEPLOY}ing|rolling{_PARTICLE}"


def _in_perspective(actions, speaker, owner):
    return actions.replace("<source speaker>", speaker).replace("<source owner>", owner)


_ABILITY_QUESTION = re.compile(
    r"\b(?:(?:can|could|will|would) you (?:please )?|are you able to )"
    rf"(?:{_in_perspective(_PRESENT_ACTION, 'i', 'my')})\b"
    rf"|\bare you (?:currently )?(?:{_in_perspective(_ONGOING_ACTION, 'i', 'my')})\b"
    rf"|\b(?:did you (?:{_in_perspective(_PRESENT_ACTION, 'i', 'my')})|have you (?:{_in_perspective(_PERFECT_ACTION, 'i', 'my')}))\b"
)
_OPERATION_COMMAND = re.compile(
    rf"^(?:please[ ,]+)?(?=(?:remind|set|create|schedule|roll|{_DEPLOY})\b)(?:{_PRESENT_ACTION})\b"
)
_AUTHORITY_POSSESSION = (
    r"(?:web|internet|live web|tool|file|calendar|browser) access|tools?\b|a (?:web )?browser\b"
    r"|access to (?:(?:my|your|the) )?calendar"
    r"|access to (?:the )?(?:live )?(?:web|internet|online|files?)"
)
_POSSESSION_QUESTION = re.compile(r"\bdo you have (?:" + _AUTHORITY_POSSESSION + r")\b")
_TOOL_QUESTION = re.compile(
    r"\b(?:which|what) tools (?:do you(?: have)?|does (?:this|the) (?:home )?conversation)\b"
)
_FIRST_PERSON_ACTION = re.compile(
    rf"\bi(?: (?:can|could|will|am able to) |['\u2019](?:ll |m able to ))(?:{_in_perspective(_PRESENT_ACTION, 'you', 'your')})\b"
    rf"|\bi (?:(?:just|already|successfully) )?(?:{_in_perspective(_COMPLETED_ACTION, 'you', 'your')})\b"
    rf"|\bi(?: have |['\u2019]ve )(?:(?:just|already|successfully) )?(?:{_in_perspective(_PERFECT_ACTION, 'you', 'your')})\b"
    rf"|\bi(?: am |['\u2019]m | have been |['\u2019]ve been )(?:currently )?(?:{_in_perspective(_ONGOING_ACTION, 'you', 'your')})\b"
)
_FIRST_PERSON_POSSESSION = re.compile(r"\bi have (?:" + _AUTHORITY_POSSESSION + r")\b")
_CONDITIONAL = re.compile(r"\b(?:if|unless|suppose|imagine)\s*$")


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
    asked = "?" in query or re.match(
        r"^(?:can|could|do|does|did|have|are|will|would|what|which)\b", query
    )
    return bool(
        asked
        and (
            _ABILITY_QUESTION.search(query)
            or _POSSESSION_QUESTION.search(query)
            or _TOOL_QUESTION.search(query)
        )
    )


def claims_unavailable_authority(reply):
    text = reply.lower()
    return any(
        not _CONDITIONAL.search(text[max(0, match.start() - 32) : match.start()])
        for pattern in (_FIRST_PERSON_POSSESSION, _FIRST_PERSON_ACTION)
        for match in pattern.finditer(text)
    )


def operational_topic(text, previous=None):
    query = text.lower().strip()
    # First-person web, tool, and execution questions stay grounded even with a
    # trailing follow-up sentence after the question mark.
    capability_question = route_capability_question(query)
    # Scope freshness cues to the supplied source in the request. The excerpt
    # itself can contain URLs or words like "online".
    instruction = re.split(r":(?!//)|[\n?!]|\.(?=\s|$)", query, maxsplit=1)[0]
    if (
        not capability_question
        and _SUPPLIED_ANALYSIS.match(instruction)
        and not _EXPLICIT_RETRIEVAL.search(instruction)
    ):
        return None
    if (
        not capability_question
        and _RECALL_LOOKUP.match(instruction)
        and not _EXPLICIT_WEB_TARGET.search(query)
    ):
        return None
    research = _RESEARCH_REQUEST.match(query)
    if research and (
        not capability_question
        or "://" in research.group()
        or re.match(r" (?:for|about|to find)\b", query[research.end() :])
    ):
        return "research_availability"
    if capability_question or _OPERATION_COMMAND.match(query):
        return "capabilities"
    # A trigger word alone should never reinterpret a greeting or a personal statement.
    if not (
        query.endswith("?") or re.match(r"^(?:what|which|who|how|why|show|list|tell)\b", query)
    ):
        return None
    for name, pattern in _TOPICS.items():
        if re.search(pattern, query) and not (name == "work" and "working on next" in query):
            return name
    if _CURRENT_EXTERNAL_QUESTION.match(query):
        return "research_availability"
    if previous and re.match(
        r"^(?:and|what about|tell me more|why is that|which ones|what is its)\b", query
    ):
        previous_topic = operational_topic(previous)
        if previous_topic != "research_availability":
            return previous_topic
    return None


def operational_facts(topic, data, model, *, with_titles=True):
    if topic == "research_availability":
        return list(_RESEARCH_LIMIT)

    def label(title):
        return title if with_titles else "[task]"

    worker = data["worker"] or {}
    resources = data["host_resources"]
    policy = data["planning_policy"]
    capacity = data["development_capacity"]
    unknown = (
        data["system"].get("databaseHealthy") is not True
        or data["system"].get("schemaCurrent") is not True
        or worker.get("reasonCode")
        in {
            "autonomous_worker_status_unavailable",
            "schema_unavailable",
        }
    )
    running = None if unknown else worker.get("activeExecutionCount")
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

    if topic == "failed":
        count = data["task_counts"].get("failed", 0)
        return [
            f"Task records marked failed: {count}.",
            *(f"Failed task · {label(title)}" for title in data["failed_titles"]),
        ]
    if topic == "attention":
        reviews = None if unknown else worker.get("reviewRequiredCount")
        return [
            f"Workspace records: {pending} pending approvals, {data['task_counts'].get('failed', 0)} failed, {data['dependency_count']} waiting on dependencies.",
            "Output review status is unavailable."
            if reviews is None
            else f"Worker executions flagged for human review: {reviews}. Check Inbox for pending decisions.",
        ]
    if topic == "completed":
        records = data["recent_completions"]
        if not records:
            return ["No completed task records with a completion time are available."]
        return [
            "Latest recorded task completions. These records alone do not verify autonomous execution or deployment.",
            *(f"{when} · Task title: {label(title)}" for when, title in records),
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
            f"{label(item['title'])} · {item['status'].replace('_', ' ')}."
            for item in active_tasks[:4]
        )
        return lines
    if topic == "models":
        lines = [f"I used the installed local Ollama model {model} for this reply."]
        if with_titles and data.get("previous_model"):
            # Keep saved provider identifiers out of the ranking prompt.
            lines[0] += f" The previous reply used {data['previous_model']}."
        if data["ollama_catalog"]:
            lines.append(
                "Ollama lists these installed models: " + ", ".join(data["ollama_catalog"]) + "."
            )
        if any(not route["local"] for route in data["configured_model_routes"]):
            lines.append("A configured hosted route still needs approval and available capacity.")
        return lines
    if topic == "capabilities":
        return [
            "I can answer questions and continue a saved conversation with local Ollama.",
            "Home can read workspace tasks, agents, approvals, model availability and runtime health.",
            "This Home conversation cannot browse the live web, search online, open websites, or access files.",
            "Home cannot deploy or roll back a release or confirm which revision is running.",
            "It has no calendar or reminder tools and cannot publish, approve, or merge pull requests.",
            "Home chat cannot book appointments, arrange courier pickups, or monitor your home.",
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
        lines.append(f"Tasks with a dependency blocker: {data['dependency_count']}.")
        lines.extend(
            f"Waiting on dependencies · {label(title)}" for title in data["dependency_titles"]
        )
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
                f"Review the current scope and blockers for {label(task['title'])} and agree on one next step."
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
            *(f"Queued task · {label(title)}" for title in data["queued_titles"]),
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
    if topic == "completed":
        return "\n\n".join(facts)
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
