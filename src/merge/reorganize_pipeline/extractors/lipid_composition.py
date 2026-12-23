from collections import defaultdict
from ..registry import extractor


@extractor
def extract_lipid_composition(ext: dict, organized: "defaultdict[str, list]") -> None:
    lipids = ext.get("lipid_composition")
    ratio_info = ext.get("lipid_composition_ratio")

    if not lipids:
        return

    if isinstance(lipids, str):
        lipids = [lipids]

    ratios: list = []
    quantification_type = None

    if isinstance(ratio_info, dict):
        ratios = ratio_info.get("ratios", [])
        quantification_type = ratio_info.get("quantification_type")
    elif isinstance(ratio_info, list):
        ratios = ratio_info
    elif ratio_info is not None:
        ratios = [ratio_info]

    if not ratios:
        ratios = [None] * len(lipids)
    while len(ratios) < len(lipids):
        ratios.append(None)

    paragraph_lipids = [
        {"lipid": lipid, "ratio": ratio} for lipid, ratio in zip(lipids, ratios)
    ]

    organized["lipid_composition"].append(
        {"components": paragraph_lipids, "quantification_type": quantification_type}
    )
