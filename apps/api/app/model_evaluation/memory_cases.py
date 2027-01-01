"""Fixed, synthetic facts and paraphrases for the competitive memory evaluation."""

from dataclasses import dataclass


@dataclass(frozen=True)
class MemoryWorld:
    project: str
    code: str
    preference: str
    preference_query: str
    location: str
    location_query: str
    old_date: str
    new_date: str
    decision: str
    procedure: str
    contact: str


WORLDS = (
    MemoryWorld(
        "Glasshouse",
        "Fern-43",
        "I prefer correspondence by email rather than phone.",
        "How should the team get in touch with me?",
        "Orchid samples are grown at the Maple conservatory.",
        "Where are the plants cultivated?",
        "March 4",
        "March 12",
        "We chose a shaded courtyard after the wind trial.",
        "For watering, test the soil moisture before opening the irrigation valve.",
        "Adrian",
    ),
    MemoryWorld(
        "Festival",
        "Stage-26",
        "I request a vegetarian meal whenever catering is ordered.",
        "What can I eat on a meat-free diet?",
        "Rehearsals are in the Riverside music hall.",
        "Where do the musicians practice?",
        "April 2",
        "April 9",
        "The committee picked the acoustic set after the soundcheck.",
        "For lighting, disconnect the dimmer before replacing a fixture.",
        "Blair",
    ),
    MemoryWorld(
        "Workshop",
        "Gasket-18",
        "I usually do my deepest work before noon.",
        "When should we schedule demanding tasks in the morning?",
        "The spare torque wrenches are in the mezzanine cabinet.",
        "Where are the extra tools stored?",
        "May 7",
        "May 17",
        "The mechanics opted for an aluminum frame after the vibration test.",
        "For calibration, reset the gauge to zero before measuring the test piece.",
        "Casey",
    ),
    MemoryWorld(
        "Archive",
        "Ledger-57",
        "I prefer paper receipts for reimbursement.",
        "Should proof of payment be printed or electronic?",
        "The original negatives are stored in the climate-controlled basement.",
        "Where are the photographic masters kept?",
        "June 15",
        "June 23",
        "The archivist approved lossless TIFF after the digitization pilot.",
        "For scanning, clean the glass and record the accession number.",
        "Devon",
    ),
    MemoryWorld(
        "Regatta",
        "Mooring-39",
        "I enjoy a quiet cabin with very little noise.",
        "What accommodations should we book to avoid loud surroundings?",
        "Boats launch from the south ramp beside the lighthouse.",
        "Where do the crews put their vessels in the water?",
        "July 6",
        "July 20",
        "The race director moved the finish line inland after the storm drill.",
        "For docking, secure the bow line before stepping ashore.",
        "Emery",
    ),
    MemoryWorld(
        "Observatory",
        "Orbit-72",
        "I use subtitles when watching any recorded presentation.",
        "How can a video be accessible without hearing the audio?",
        "The photometer is housed in the eastern dome.",
        "Which building holds the light-measuring instrument?",
        "August 4",
        "August 28",
        "The astronomers selected red filters after the exposure comparison.",
        "For alignment, level the mount before pointing at the reference star.",
        "Frankie",
    ),
)
