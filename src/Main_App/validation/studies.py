"""Study choices shared by the desktop and the installed command-line interface."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Study:
    title: str
    input_hint: str
    archive: str


STUDIES = {
    "rifon_2026": Study("Rifon · Letters and digits", "Letswave recording, processing history and released spectrum for the selected condition.", "https://osf.io/jxezd/"),
    "baker_2025": Study("Baker · Happy and angry faces", "Reviewed EEGLAB epochs, including the companion FDT file for participant 034.", "https://osf.io/syp3d/"),
    "derosa_2022": Study("De Rosa · Words and letter strings", "Four condition MAT files containing the published participant amplitude spectra.", "https://osf.io/pcvxe/"),
    "barnes_2021": Study("Barnes · Word and face detection", "Extracted eegdata folder with the original BioSemi trial recordings. The archive omits participant 2’s three face trials.", "https://osf.io/hkz75/"),
    "mazancieux_2026": Study("Mazancieux · Conscious face perception", "Folder containing EEG and Behaviour. The archive has EEG for 30 of the 32 published participants.", "https://osf.io/7hkn6/"),
}
