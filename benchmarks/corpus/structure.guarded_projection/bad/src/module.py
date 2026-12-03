def project(source: S, target: T) -> None:
    if source.a is not None:
        target.a = source.a
    if source.b is not None:
        target.b = source.b
    if source.c is not None:
        target.c = source.c
