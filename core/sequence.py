"""The fixed photo sequence every site follows.

Excavation, Foundation and Concrete: Start → Middle → End → Close-up.  Completed: End → Close-up.
At each step the Talati uploads ONE SET of 3 photos (three sides of the site) together.
The next step unlocks only after the TDO / DDO approves the set.
"""
STAGES = ["excavation", "foundation", "concrete", "completed"]
POSITIONS = {"excavation": ["start", "middle", "end", "closeup"], "foundation": ["start", "middle", "end", "closeup"],
             "concrete": ["start", "middle", "end", "closeup"], "completed": ["end", "closeup"]}
STEPS = [(st, pos) for st in STAGES for pos in POSITIONS[st]]          # 14 steps
SIDES = 3                                                              # photos per set

STAGE_LABEL = {"excavation": ("Excavation", "ખોદકામ", "खुदाई"), "foundation": ("Foundation", "પાયો", "नींव"),
               "concrete": ("Concrete", "કોંક્રિટ", "कंक्रीट"), "completed": ("Completed", "પૂર્ણ", "पूर्ण")}
POS_LABEL = {"start": ("Start", "શરૂઆત", "शुरुआत"), "middle": ("Middle", "વચ્ચે", "बीच"),
             "end": ("End", "અંત", "अंत"), "closeup": ("Close-up", "નજીકથી", "पास से")}
# where the Talati must stand (fraction along a linear work); close-up may be anywhere on the work
POS_T = {"start": 0.0, "middle": 0.5, "end": 1.0, "closeup": None}


def step(i):
    return STEPS[i] if 0 <= i < len(STEPS) else (None, None)


def label(i, lang="en"):
    st, pos = step(i)
    if st is None:
        return "All steps done" if lang == "en" else "બધાં પગલાં પૂર્ણ"
    k = {"en": 0, "gu": 1, "hi": 2}[lang]
    return f"{STAGE_LABEL[st][k]} · {POS_LABEL[pos][k]}"


def target_point(work, position):
    """(lat, lng, kind) the photo must be taken at. kind = 'point' | 'alignment'."""
    if work.end_lat is None or work.end_lng is None:
        return work.sanctioned_lat, work.sanctioned_lng, "point"
    t = POS_T.get(position)
    if t is None:  # close-up: anywhere along the alignment
        return None, None, "alignment"
    return (work.sanctioned_lat + (work.end_lat - work.sanctioned_lat) * t,
            work.sanctioned_lng + (work.end_lng - work.sanctioned_lng) * t, "point")
