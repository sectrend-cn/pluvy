from vendor import send


class Item:
    value: int


def publish(item: Item) -> None:
    send(item)
