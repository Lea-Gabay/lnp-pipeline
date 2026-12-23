from collections import defaultdict
from ..registry import post_processor

@post_processor
def study_theragnosis(organized: "defaultdict[str, list]") -> None:
    if "study_strategy" not in organized:
        print("sem tumor model")
        return

    study_strategies = organized["study_strategy"]
    filtered = []

    if (
        ("Therapy" in study_strategies and "Diagnosis" in study_strategies)
        or "Theranostics" in study_strategies
    ):
        filtered.append("Theranostics")
    else:
        filtered = study_strategies

    organized["study_strategy"] = filtered




