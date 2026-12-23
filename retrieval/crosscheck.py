"""Cross-check campus labels from visible text, ignoring IDs and generated metadata."""
import re
from collections import Counter, defaultdict

from .campus import SERVICES

DOC = re.compile(r"(\w+) campus offers (.+) in the (morning|afternoon) at desk \d+\.")
PATTERNS = [
    re.compile(r"Where does (?P<site>\w+) campus offer (?P<intent>.+) in the (?P<time>\w+)\?"),
    re.compile(r"Where can I (?P<intent>.+) at (?P<site>\w+) in the (?P<time>\w+)\?"),
    re.compile(r"At (?P<site>\w+), (?P<intent>.+)\. Which desk can help (?P<time>.+)\?"),
    re.compile(r"Which desks offer (?P<intent>.+) at (?P<site>\w+) across all time slots\?"),
]
PERIOD = {"morning": "morning", "afternoon": "afternoon",
          "before noon": "morning", "after noon": "afternoon", None: None}


def check(docs, queries, labels):
    intents = {}
    for service, aliases in SERVICES.items():
        for phrase in (service, *aliases):
            if phrase in intents:
                raise ValueError("ambiguous service phrase")
            intents[phrase] = service
    by_service = defaultdict(dict)
    for did, text in docs.items():
        match = DOC.fullmatch(text)
        if not match:
            raise ValueError(f"unrecognized document: {did}")
        site, service, period = match.groups()
        if service not in SERVICES or (site, period) in by_service[service]:
            raise ValueError(f"unknown or ambiguous service desk: {did}")
        by_service[service][site, period] = did
    totals = Counter()
    for qid, text in queries.items():
        matches = [m for pattern in PATTERNS if (m := pattern.fullmatch(text))]
        if len(matches) != 1:
            raise ValueError(f"unrecognized query: {qid}")
        site, phrase = matches[0].group("site", "intent")
        time = matches[0].groupdict().get("time")
        if phrase not in intents or time not in PERIOD:
            raise ValueError(f"unrecognized constraints: {qid}")
        period = PERIOD[time]
        candidates = by_service[intents[phrase]]
        on_site = {did for (location, _), did in candidates.items() if location == site}
        on_time = {did for (_, slot), did in candidates.items() if not period or slot == period}
        positive = on_site & on_time
        negative = on_site ^ on_time
        expected = {**dict.fromkeys(positive, 1), **dict.fromkeys(negative, 0)}
        if len(positive) != (1 if period else 2) or labels[qid] != expected:
            raise ValueError(f"visible constraints disagree with qrels: {qid}")
        totals.update(positives=len(positive), negatives=len(negative),
                      unjudged=len(docs) - len(expected))
    return dict(totals, documents=len(docs), queries=len(queries))
