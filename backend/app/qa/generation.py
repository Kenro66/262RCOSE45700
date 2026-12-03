"""Optional native output constraints for the existing Single answer contract."""

from collections.abc import Callable


def single_generator(config: dict[str, str], default: Callable) -> Callable:
    """Keep legacy callables unchanged; constrain Gemma without changing messages."""
    if config.get("GENERATION_PROFILE", "legacy").strip().lower() != "furiosa_gemma":
        return default

    def generate(messages):
        return default(messages, response_format={
            "type": "json_schema",
            "json_schema": {
                "name": "single_answer", "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {
                        "answer": {"type": "string"},
                        "insufficient_evidence": {"type": "boolean"},
                    },
                    "required": ["answer", "insufficient_evidence"],
                    "additionalProperties": False,
                },
            },
        })

    return generate
