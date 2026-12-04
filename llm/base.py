from abc import ABC, abstractmethod


class LLMClient(ABC):
    """What every provider adapter must offer.

    `max_tokens` is part of the contract because callers bound the answer:
    the cleaning planner asks for a small JSON plan, the architect for a long
    document. A provider that ignores the bound still has to accept it.
    """

    @abstractmethod
    def generate(self, prompt: str, max_tokens: int = 4096) -> str:
        ...
