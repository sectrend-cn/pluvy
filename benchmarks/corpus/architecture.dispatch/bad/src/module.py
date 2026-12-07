def supports(provider: str, rule_id: str) -> bool:
    default_selector = rule_id == "type.broad"
    return provider == "github" and not default_selector
