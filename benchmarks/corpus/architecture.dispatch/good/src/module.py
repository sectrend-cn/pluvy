def supports(provider: str, compare: str) -> bool:
    return provider == compare


def matches_default_selector(rule_id: str) -> bool:
    return rule_id == "type.broad"
