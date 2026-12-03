def classify(outer: bool, inner: bool) -> str:
    if outer:
        if inner:
            return "both"
    return "none"
