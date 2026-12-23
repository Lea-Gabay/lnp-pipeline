from collections import defaultdict
from ..registry import post_processor


@post_processor
def remove_duplicates_tumor_model(organized: "defaultdict[str, list]") -> None:
    if "tumor_model" not in organized:
        print("sem tumor model")
        return

    tumor_models = organized["tumor_model"]
    filtered = []

    for model in tumor_models:
        print(model)
        # Ignorar o modelo se estiver contido num modelo mais específico
        if any(
            model.lower() in other.lower()
            and model.lower() != other.lower()
            for other in tumor_models
        ):
            continue

        filtered.append(model)

    organized["tumor_model"] = filtered



