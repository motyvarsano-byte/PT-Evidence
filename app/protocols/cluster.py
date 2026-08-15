"""Group per-study interventions into treatment methods for display.

Clustering is presentational only: it decides which rows sit under which
heading and never alters, merges or averages the rows themselves. Each row
stays bound to the single study it came from.

Two mechanisms, in order:
1. A curated clinical synonym map — "PFMT", "Kegel exercises" and "pelvic
   floor muscle training" are one method, and a therapist expects to see them
   under one heading.
2. Token-set similarity for everything the map does not know, tuned so that
   wording differences merge ("wrist proprioception drills" /
   "proprioception drills for the wrist") while genuinely different
   interventions that share a word do not ("aerobic" vs "aquatic" exercise).
"""
from __future__ import annotations

from .grounding import normalize
from .models import InterventionRecord, TreatmentMethod

# Merge threshold for unmapped names. 0.6 keeps "aerobic exercise" and
# "aquatic exercise" (0.33) apart while merging reworded phrasings.
SIMILARITY_THRESHOLD = 0.6

# Everything that amounts to "they exercised, but the abstract does not say
# how". Named rather than hidden: a therapist should see that the evidence
# exists without being told it describes a specific protocol.
GENERIC_EXERCISE = "Exercise therapy (protocol not specified)"

# Curated clinical synonyms, most specific first: the first entry whose every
# trigger phrase appears in the name wins. Triggers are matched against the
# normalized name, so casing, hyphens and punctuation do not matter.
_SYNONYMS: list[tuple[tuple[str, ...], str]] = [
    (("pelvic floor muscle",), "Pelvic floor muscle training"),
    (("pfmt",), "Pelvic floor muscle training"),
    (("kegel",), "Pelvic floor muscle training"),
    (("heavy slow resistance",), "Heavy slow resistance training"),
    (("hsr",), "Heavy slow resistance training"),
    (("eccentric",), "Eccentric loading"),
    (("isometric",), "Isometric exercise"),
    (("blood flow restriction",), "Blood flow restriction training"),
    (("bfr",), "Blood flow restriction training"),
    (("extracorporeal shockwave",), "Shockwave therapy"),
    (("shockwave",), "Shockwave therapy"),
    (("shock wave",), "Shockwave therapy"),
    (("eswt",), "Shockwave therapy"),
    (("dry needling",), "Dry needling"),
    (("acupuncture",), "Acupuncture"),
    (("manual therapy",), "Manual therapy"),
    (("mobilisation",), "Manual therapy"),
    (("mobilization",), "Manual therapy"),
    (("manipulation",), "Manual therapy"),
    (("massage",), "Soft-tissue therapy"),
    (("soft tissue",), "Soft-tissue therapy"),
    (("motor control",), "Motor control / stabilisation exercise"),
    (("core stability",), "Motor control / stabilisation exercise"),
    (("stabilisation",), "Motor control / stabilisation exercise"),
    (("stabilization",), "Motor control / stabilisation exercise"),
    (("neuromuscular",), "Neuromuscular training"),
    (("proprioceptive training",), "Neuromuscular training"),
    (("aquatic",), "Aquatic exercise"),
    (("hydrotherapy",), "Aquatic exercise"),
    (("aerobic",), "Aerobic exercise"),
    (("resistance training",), "Resistance training"),
    (("strength training",), "Resistance training"),
    (("strengthening",), "Resistance training"),
    (("stretching",), "Stretching"),
    (("yoga",), "Yoga"),
    (("pilates",), "Pilates"),
    (("tai chi",), "Tai chi"),
    (("telerehabilitation",), "Telerehabilitation"),
    (("tele rehabilitation",), "Telerehabilitation"),
    (("biofeedback",), "Biofeedback"),
    (("electrical stimulation",), "Electrical stimulation"),
    (("nmes",), "Electrical stimulation"),
    (("tens",), "Electrical stimulation"),
    (("vaginal cone",), "Vaginal cones"),
    (("pessary",), "Pessary"),
    (("kinesio",), "Taping"),
    (("taping",), "Taping"),
    (("orthosis",), "Orthoses / bracing"),
    (("orthotic",), "Orthoses / bracing"),
    (("insole",), "Orthoses / bracing"),
    (("brace",), "Orthoses / bracing"),
    (("bracing",), "Orthoses / bracing"),
    (("traction",), "Traction"),
    (("photobiomodulation",), "Laser / photobiomodulation"),
    (("laser",), "Laser / photobiomodulation"),
    (("therapeutic ultrasound",), "Therapeutic ultrasound"),
    (("ultrasound therapy",), "Therapeutic ultrasound"),
    (("whole body vibration",), "Whole-body vibration"),
    (("virtual reality",), "Virtual reality rehabilitation"),
    (("mirror therapy",), "Mirror therapy"),
    (("pain neuroscience education",), "Pain neuroscience education"),
    (("cognitive functional therapy",), "Cognitive functional therapy"),
    (("cognitive behavioural",), "Cognitive behavioural therapy"),
    (("cognitive behavioral",), "Cognitive behavioural therapy"),
    (("patient education",), "Education / advice"),
    (("education",), "Education / advice"),
    (("advice",), "Education / advice"),
    # Catch-all, deliberately LAST so every specific method above wins first.
    # Live run on 2026-08-15: an Achilles panel fragmented into "Exercise
    # programme", "Exercise therapy" and "Daily physiotherapy" as three
    # single-study headings that told the clinician nothing. One honest
    # bucket beats three that pretend to be distinct treatments.
    (("exercise therapy",), GENERIC_EXERCISE),
    (("exercise programme",), GENERIC_EXERCISE),
    (("exercise program",), GENERIC_EXERCISE),
    (("physiotherapy",), GENERIC_EXERCISE),
    (("physical therapy",), GENERIC_EXERCISE),
    (("exercise",), GENERIC_EXERCISE),
    (("rehabilitation",), GENERIC_EXERCISE),
]


def canonical_name(raw: str) -> str:
    """The heading a given intervention name belongs under."""
    key = normalize(raw)
    if not key:
        return ""
    # Whole-phrase matching only. Substring matching would read "traction"
    # out of "scapular retraction" and file a shoulder drill under spinal
    # traction — a wrong heading over a correctly cited row is still wrong.
    padded = f" {key} "
    for triggers, label in _SYNONYMS:
        if all(f" {t} " in padded for t in triggers):
            return label
    # Unknown intervention: keep the clinician's own wording, tidied.
    return key[:1].upper() + key[1:]


def _similarity(a: str, b: str) -> float:
    """Jaccard overlap of the two names' token sets."""
    ta, tb = set(a.split()), set(b.split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def cluster_records(records: list[InterventionRecord]) -> list[TreatmentMethod]:
    """Group records into treatment methods, strongest support first."""
    methods: list[TreatmentMethod] = []
    keys: list[str] = []  # normalized canonical name per method, same index

    for record in records:
        label = canonical_name(record.name)
        if not label:
            continue
        key = normalize(label)

        index = keys.index(key) if key in keys else -1
        if index < 0:
            # No exact heading yet — fall back to the closest existing one.
            best, best_score = -1, 0.0
            for i, existing in enumerate(keys):
                score = _similarity(key, existing)
                if score > best_score:
                    best, best_score = i, score
            if best_score >= SIMILARITY_THRESHOLD:
                index = best

        if index < 0:
            methods.append(TreatmentMethod(name=label, records=[record]))
            keys.append(key)
            continue

        # One study reporting the same method twice is still one study.
        if any(r.pmid == record.pmid for r in methods[index].records):
            continue
        methods[index].records.append(record)

    methods.sort(key=lambda m: (-len(m.records), m.name))
    return methods
