from typing import Protocol


class TransientFailure(Exception):
    """Worth trying again."""


class PermanentFailure(Exception):
    """Trying again gives the same result."""


class Embedder(Protocol):
    name: str  # changes with the model, because vectors of two models cannot be compared
    dimensions: int

    def embed(self, text: str) -> list[float]: ...


class ImageSource(Protocol):
    def read(self, *reference: str) -> bytes | None:
        """None when it does not exist any more."""


class Geocoder(Protocol):
    def locate(self, place: str) -> tuple[float, float] | None:
        """None when the place is unknown or ambiguous."""


class Publisher(Protocol):
    def publish(self, event: dict) -> None:
        """Returns only when the broker has the event."""
