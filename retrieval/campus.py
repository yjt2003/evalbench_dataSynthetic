"""Versioned, deterministic English campus retrieval fixture."""
import random
from itertools import product

VERSION = "2.0.0"
SITES = {"dev": ("Maple", "Willow"), "test": ("Cedar", "Birch", "Oak", "Pine")}
LARGE_VERSION = "2.1.0"
LAYOUTS = {
    VERSION: SITES,
    LARGE_VERSION: {
        "dev": SITES["dev"] + ("Aspen", "Hazel"),
        "test": SITES["test"] + ("Elm", "Spruce", "Cypress", "Fir", "Poplar", "Alder",
                                 "Chestnut", "Juniper", "Walnut", "Ash", "Beech", "Cherry"),
    },
}
TIMES = {"morning": "before noon", "afternoon": "after noon"}
# Literal label, paraphrase, indirect intent. Each service has its own desk.
SERVICES = {
    "bicycle repairs": ("get my bike fixed", "my bike chain has snapped"),
    "laptop loans": ("borrow a notebook computer", "I need a portable PC on loan"),
    "student card replacement": ("replace a lost campus ID", "I lost my student ID and need a new one"),
    "essay feedback": ("get comments on my paper", "I need someone to review my draft"),
    "poster printing": ("print a large research display", "I need a paper copy of my conference poster"),
    "resume reviews": ("get feedback on my CV", "I need my job history checked before applying"),
    "guitar lessons": ("learn to play the guitar", "I need help learning chords on a six-string"),
    "locker rentals": ("rent a storage locker", "I need a secure cabinet for my belongings"),
    "passport photos": ("get a visa portrait taken", "I need a headshot for a travel document"),
    "math tutoring": ("get help with algebra", "I am stuck on a calculus problem"),
    "parcel collection": ("pick up a package", "a delivery is waiting for me to collect"),
    "textbook returns": ("give back a course book", "my borrowed textbook is due back today"),
}
GROUPS = ("easy", "medium", "hard", "multi")


def from_manifest(manifest):
    return generate(manifest["split"], manifest["seed"], manifest["version"])


def generate(split, seed, version=VERSION):
    sites = LAYOUTS[version][split]
    rng = random.Random(seed)
    rooms = iter(rng.sample(range(100, 1000), len(sites) * len(SERVICES) * len(TIMES)))
    docs, queries = {}, {}
    for n, (site, service) in enumerate(product(sites, SERVICES), 1):
        action, problem = SERVICES[service]
        base = dict(site=site, service=service)
        for period, indirect in TIMES.items():
            key = f"{site}-{n:03}-{period}"
            room = next(rooms)
            docs[f"D{key}"] = dict(
                **base, period=period,
                text=f"{site} campus offers {service} in the {period} at desk {room}.",
            )
            variants = {
                "easy": f"Where does {site} campus offer {service} in the {period}?",
                "medium": f"Where can I {action} at {site} in the {period}?",
                "hard": f"At {site}, {problem}. Which desk can help {indirect}?",
            }
            for group, text in variants.items():
                queries[f"Q{key}-{group}"] = dict(
                    **base, period=period, group=group, text=text,
                )
        queries[f"Q{site}-{n:03}-multi"] = dict(
            **base, period=None, group="multi",
            text=f"Which desks offer {service} at {site} across all time slots?",
        )
    return docs, queries


def judgments(docs, query):
    """Positive if all stated constraints match. Near misses violate one constraint."""
    judgments = {}
    for did, doc in docs.items():
        if doc["service"] != query["service"]:
            continue
        wrong_site = doc["site"] != query["site"]
        wrong_time = query["period"] is not None and doc["period"] != query["period"]
        if not wrong_site and not wrong_time:
            judgments[did] = 1
        elif wrong_site != wrong_time:
            judgments[did] = 0
    return judgments
